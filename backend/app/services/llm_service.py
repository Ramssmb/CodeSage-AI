import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import Settings
from app.core.exceptions import AppException

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LLMCompletion:
    content: str
    provider: str
    model: str
    prompt_tokens: int | None
    completion_tokens: int | None


class LLMProvider(Protocol):
    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
    ) -> LLMCompletion: ...

    async def health_check(self) -> bool: ...


class OpenAICompatibleProvider:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.transport = transport
        self.provider = settings.llm_provider
        if self.provider == "openai":
            self.base_url = settings.llm_base_url or "https://api.openai.com/v1"
        elif self.provider == "ollama":
            self.base_url = settings.llm_base_url or "http://127.0.0.1:11434/v1"
        else:
            raise ValueError("An OpenAI-compatible provider must be configured.")

    async def health_check(self) -> bool:
        headers = {"Accept": "application/json"}
        if self.provider == "openai" and self.settings.llm_api_key is not None:
            headers["Authorization"] = f"Bearer {self.settings.llm_api_key.get_secret_value()}"
        timeout = httpx.Timeout(min(self.settings.llm_timeout_seconds, 5))
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                transport=self.transport,
            ) as client:
                response = await client.get(f"{self.base_url}/models", headers=headers)
        except httpx.HTTPError as exc:
            logger.warning(
                "LLM provider health check failed",
                extra={"provider": self.provider, "error_type": type(exc).__name__},
            )
            return False
        return response.is_success and not response.is_redirect

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
    ) -> LLMCompletion:
        headers = {"Accept": "application/json"}
        if self.provider == "openai" and self.settings.llm_api_key is not None:
            headers["Authorization"] = f"Bearer {self.settings.llm_api_key.get_secret_value()}"
        body = {
            "model": self.settings.llm_model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.1,
        }
        timeout = httpx.Timeout(self.settings.llm_timeout_seconds)
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            transport=self.transport,
        ) as client:
            for attempt in range(self.settings.llm_max_retries + 1):
                try:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=body,
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    if attempt < self.settings.llm_max_retries:
                        await asyncio.sleep(min(0.25 * (2**attempt), 2))
                        continue
                    logger.warning(
                        "LLM provider request failed",
                        extra={"provider": self.provider, "error_type": type(exc).__name__},
                    )
                    raise AppException(
                        503,
                        "llm_provider_unavailable",
                        "The configured AI provider is unavailable.",
                    ) from None

                if response.status_code == 429:
                    if attempt < self.settings.llm_max_retries:
                        await asyncio.sleep(self._retry_delay(response, attempt))
                        continue
                    raise AppException(
                        429, "llm_rate_limited", "The configured AI provider is rate limited."
                    )
                if response.status_code >= 500:
                    if attempt < self.settings.llm_max_retries:
                        await asyncio.sleep(min(0.25 * (2**attempt), 2))
                        continue
                    raise AppException(
                        503,
                        "llm_provider_unavailable",
                        "The configured AI provider is unavailable.",
                    )
                if response.is_redirect or response.status_code >= 400:
                    logger.warning(
                        "LLM provider rejected a request",
                        extra={
                            "provider": self.provider,
                            "status_code": response.status_code,
                        },
                    )
                    raise AppException(
                        502,
                        "llm_provider_error",
                        "The configured AI provider rejected the request.",
                    )
                return self._parse_completion(response)
        raise AppException(
            503, "llm_provider_unavailable", "The configured AI provider is unavailable."
        )

    def _parse_completion(self, response: httpx.Response) -> LLMCompletion:
        try:
            payload = response.json()
            choice = payload["choices"][0]
            content = choice["message"]["content"]
            model = payload.get("model", self.settings.llm_model)
            usage = payload.get("usage") or {}
            prompt_tokens = usage.get("prompt_tokens")
            completion_tokens = usage.get("completion_tokens")
        except (ValueError, KeyError, IndexError, TypeError):
            raise AppException(
                502, "llm_response_invalid", "The AI provider returned an invalid response."
            ) from None
        if (
            not isinstance(content, str)
            or not content.strip()
            or len(content) > 50_000
            or not isinstance(model, str)
            or not model
            or not self._valid_token_count(prompt_tokens)
            or not self._valid_token_count(completion_tokens)
        ):
            raise AppException(
                502, "llm_response_invalid", "The AI provider returned an invalid response."
            )
        return LLMCompletion(
            content=content.strip(),
            provider=self.provider,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    @staticmethod
    def _valid_token_count(value: object) -> bool:
        return value is None or (
            isinstance(value, int) and not isinstance(value, bool) and value >= 0
        )

    @staticmethod
    def _retry_delay(response: httpx.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        try:
            return (
                min(max(float(retry_after), 0), 5)
                if retry_after is not None
                else min(0.25 * (2**attempt), 2)
            )
        except ValueError:
            return min(0.25 * (2**attempt), 2)


def create_llm_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "none":
        raise AppException(
            503, "llm_not_configured", "Configure an LLM provider to use repository chat."
        )
    return OpenAICompatibleProvider(settings)


async def check_llm_availability(settings: Settings) -> str:
    if settings.llm_provider == "none":
        return "not_configured"
    provider = OpenAICompatibleProvider(settings)
    return "available" if await provider.health_check() else "unavailable"
