import asyncio

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.exceptions import AppException
from app.services.llm_service import OpenAICompatibleProvider


def _settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        llm_provider="openai",
        llm_api_key=SecretStr("test-api-key"),
        llm_model="test-model",
        **overrides,
    )


def _success_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "test-model",
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        },
    )


def test_openai_compatible_provider_sends_configured_model_and_tracks_usage() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _success_response()

    provider = OpenAICompatibleProvider(_settings(), transport=httpx.MockTransport(handler))
    result = asyncio.run(
        provider.complete([{"role": "user", "content": "question"}], max_tokens=300)
    )

    assert result.content == '{"ok": true}'
    assert result.provider == "openai"
    assert result.prompt_tokens == 11
    assert result.completion_tokens == 7
    assert captured[0].url == "https://api.openai.com/v1/chat/completions"
    assert captured[0].headers["Authorization"] == "Bearer test-api-key"
    assert b'"max_tokens":300' in captured[0].content


def test_ollama_uses_its_openai_compatible_api_without_authentication() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _success_response()

    settings = Settings(_env_file=None, app_env="test", llm_provider="ollama", llm_model="local")
    provider = OpenAICompatibleProvider(settings, transport=httpx.MockTransport(handler))

    asyncio.run(provider.complete([{"role": "user", "content": "question"}], max_tokens=300))

    assert str(captured[0].url) == "http://127.0.0.1:11434/v1/chat/completions"
    assert "Authorization" not in captured[0].headers


def test_provider_retries_rate_limits_and_handles_invalid_responses() -> None:
    calls = 0

    def retry_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return _success_response()

    provider = OpenAICompatibleProvider(
        _settings(llm_max_retries=1),
        transport=httpx.MockTransport(retry_handler),
    )
    result = asyncio.run(
        provider.complete([{"role": "user", "content": "question"}], max_tokens=300)
    )
    assert calls == 2
    assert result.completion_tokens == 7

    invalid_provider = OpenAICompatibleProvider(
        _settings(),
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={})),
    )
    with pytest.raises(AppException) as error:
        asyncio.run(
            invalid_provider.complete([{"role": "user", "content": "question"}], max_tokens=300)
        )
    assert error.value.code == "llm_response_invalid"


def test_provider_rate_limit_exhaustion_and_missing_configuration_are_explicit() -> None:
    provider = OpenAICompatibleProvider(
        _settings(llm_max_retries=0),
        transport=httpx.MockTransport(lambda _request: httpx.Response(429)),
    )
    with pytest.raises(AppException) as error:
        asyncio.run(provider.complete([{"role": "user", "content": "q"}], max_tokens=100))
    assert error.value.status_code == 429

    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="test", llm_provider="openai")


def test_provider_transport_failure_returns_safe_unavailable_error() -> None:
    def failed_request(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sensitive provider detail", request=request)

    provider = OpenAICompatibleProvider(
        _settings(llm_max_retries=0),
        transport=httpx.MockTransport(failed_request),
    )
    with pytest.raises(AppException) as error:
        asyncio.run(provider.complete([{"role": "user", "content": "question"}], max_tokens=300))

    assert error.value.code == "llm_provider_unavailable"
    assert "sensitive provider detail" not in error.value.message


def test_provider_health_check_does_not_follow_redirects_or_expose_credentials() -> None:
    captured: list[httpx.Request] = []

    def available(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"data": []})

    provider = OpenAICompatibleProvider(
        _settings(llm_timeout_seconds=5),
        transport=httpx.MockTransport(available),
    )
    assert asyncio.run(provider.health_check()) is True
    assert str(captured[0].url) == "https://api.openai.com/v1/models"
    assert captured[0].headers["Authorization"] == "Bearer test-api-key"

    redirected = OpenAICompatibleProvider(
        _settings(),
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(302, headers={"Location": "https://attacker.example"})
        ),
    )
    assert asyncio.run(redirected.health_check()) is False
