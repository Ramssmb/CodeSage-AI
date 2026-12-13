import asyncio
import base64
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.core.config import Settings
from app.core.exceptions import AppException

OWNER_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
GIT_SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{40,64}$")


@dataclass(frozen=True)
class GitHubRepositoryURL:
    owner: str
    repository: str
    canonical_url: str


def validate_github_repository_url(value: str) -> GitHubRepositoryURL:
    if (
        not value
        or len(value) > 2_048
        or value != value.strip()
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
        or "?" in value
        or "#" in value
    ):
        raise ValueError("Provide a valid HTTPS GitHub repository URL.")

    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Provide a valid HTTPS GitHub repository URL.") from exc

    if (
        parsed.scheme.lower() != "https"
        or parsed.hostname != "github.com"
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
        or "%" in parsed.path
        or "\\" in parsed.path
    ):
        raise ValueError("Only direct HTTPS GitHub repository URLs are supported.")

    path = parsed.path[1:] if parsed.path.startswith("/") else parsed.path
    if path.endswith("/"):
        path = path[:-1]
    segments = path.split("/")
    if len(segments) != 2 or any(not segment for segment in segments):
        raise ValueError("URL path must contain exactly an owner and repository.")

    owner, repository = segments
    if repository.lower().endswith(".git"):
        repository = repository[:-4]
    if (
        not OWNER_PATTERN.fullmatch(owner)
        or not REPOSITORY_PATTERN.fullmatch(repository)
        or repository in {".", ".."}
        or repository.startswith(".")
        or repository.endswith(".")
    ):
        raise ValueError("The GitHub owner or repository name is invalid.")

    return GitHubRepositoryURL(
        owner=owner,
        repository=repository,
        canonical_url=f"https://github.com/{owner.lower()}/{repository.lower()}",
    )


class GitHubClient:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "RepoSage/0.1",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        token = (
            settings.github_token.get_secret_value() if settings.github_token is not None else ""
        )
        if token:
            headers["Authorization"] = f"Bearer {token}"

        self.settings = settings
        self._sleep = sleep
        self._client = httpx.AsyncClient(
            base_url="https://api.github.com",
            headers=headers,
            timeout=httpx.Timeout(settings.github_timeout_seconds),
            follow_redirects=False,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_json(self, path: str, *, params: dict[str, str] | None = None) -> Any:
        parsed_path = urlsplit(path)
        if (
            not path.startswith("/")
            or path.startswith("//")
            or "\\" in path
            or parsed_path.scheme
            or parsed_path.netloc
            or parsed_path.query
            or parsed_path.fragment
            or any(segment in {".", ".."} for segment in parsed_path.path.split("/"))
        ):
            raise AppException(400, "github_path_invalid", "Invalid internal GitHub API path.")
        for attempt in range(self.settings.github_max_retries + 1):
            try:
                async with self._client.stream("GET", path, params=params) as response:
                    status = response.status_code
                    if 300 <= status < 400:
                        raise AppException(
                            502,
                            "github_redirect_rejected",
                            "GitHub API returned an unexpected redirect.",
                        )

                    if status == 429 or (
                        status == 403 and response.headers.get("X-RateLimit-Remaining") == "0"
                    ):
                        if attempt < self.settings.github_max_retries:
                            await self._sleep(self._retry_delay(response.headers))
                            continue
                        raise AppException(
                            429,
                            "github_rate_limited",
                            "GitHub API rate limit reached. Retry later.",
                        )

                    if status in {500, 502, 503, 504}:
                        if attempt < self.settings.github_max_retries:
                            await self._sleep(self._backoff_delay(attempt))
                            continue
                        raise AppException(
                            502,
                            "github_unavailable",
                            "GitHub API is temporarily unavailable.",
                        )

                    if status == 404:
                        raise AppException(
                            404, "github_not_found", "GitHub resource was not found."
                        )
                    if status in {401, 403}:
                        raise AppException(
                            502,
                            "github_access_denied",
                            "GitHub API denied access to the requested resource.",
                        )
                    if status != 200:
                        raise AppException(
                            502,
                            "github_api_error",
                            "GitHub API could not process the request.",
                        )

                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > self.settings.max_github_api_response_bytes:
                            raise AppException(
                                413,
                                "github_response_too_large",
                                "GitHub API response exceeds the configured limit.",
                            )
                try:
                    return json.loads(body)
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise AppException(
                        502, "github_invalid_response", "GitHub API returned invalid JSON."
                    ) from exc
            except httpx.TimeoutException as exc:
                if attempt < self.settings.github_max_retries:
                    await self._sleep(self._backoff_delay(attempt))
                    continue
                raise AppException(504, "github_timeout", "GitHub API request timed out.") from exc
            except httpx.RequestError as exc:
                if attempt < self.settings.github_max_retries:
                    await self._sleep(self._backoff_delay(attempt))
                    continue
                raise AppException(
                    502, "github_network_error", "Could not connect to GitHub API."
                ) from exc
        raise AppException(502, "github_unavailable", "GitHub API is temporarily unavailable.")

    async def get_repository(self, owner: str, repository: str) -> dict[str, Any]:
        data = await self.get_json(self._repository_path(owner, repository))
        if not isinstance(data, dict):
            raise AppException(
                502, "github_invalid_response", "GitHub returned invalid repository data."
            )
        return data

    async def get_branches(
        self, owner: str, repository: str, max_branches: int
    ) -> list[dict[str, Any]]:
        branches: list[dict[str, Any]] = []
        max_pages = (max_branches + 99) // 100 + 1
        for page in range(1, max_pages + 1):
            result = await self.get_json(
                f"{self._repository_path(owner, repository)}/branches",
                params={"per_page": "100", "page": str(page)},
            )
            if not isinstance(result, list) or any(not isinstance(item, dict) for item in result):
                raise AppException(
                    502, "github_invalid_response", "GitHub returned invalid branch data."
                )
            if len(branches) + len(result) > max_branches:
                raise AppException(
                    413,
                    "github_branch_limit_exceeded",
                    "Repository has more branches than the configured limit.",
                )
            branches.extend(result)
            if len(result) < 100:
                break
        else:
            raise AppException(
                413,
                "github_branch_limit_exceeded",
                "Repository has more branches than the configured limit.",
            )
        return branches

    async def get_recent_commits(
        self, owner: str, repository: str, *, limit: int = 10
    ) -> list[dict[str, Any]]:
        result = await self.get_json(
            f"{self._repository_path(owner, repository)}/commits",
            params={"per_page": str(limit)},
        )
        if not isinstance(result, list) or any(not isinstance(item, dict) for item in result):
            raise AppException(
                502, "github_invalid_response", "GitHub returned invalid commit data."
            )
        return result

    async def get_branch(self, owner: str, repository: str, branch: str) -> dict[str, Any]:
        path = f"{self._repository_path(owner, repository)}/branches/{quote(branch, safe='')}"
        result = await self.get_json(path)
        if not isinstance(result, dict):
            raise AppException(
                502, "github_invalid_response", "GitHub returned invalid branch data."
            )
        return result

    async def get_tree(self, owner: str, repository: str, commit_sha: str) -> dict[str, Any]:
        if not GIT_SHA_PATTERN.fullmatch(commit_sha):
            raise AppException(
                502, "github_invalid_response", "GitHub returned an invalid commit ID."
            )
        path = f"{self._repository_path(owner, repository)}/git/trees/{commit_sha}"
        result = await self.get_json(path, params={"recursive": "1"})
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("tree"), list)
            or not isinstance(result.get("truncated"), bool)
        ):
            raise AppException(502, "github_invalid_response", "GitHub returned invalid tree data.")
        return result

    async def get_blob(self, owner: str, repository: str, blob_sha: str) -> bytes:
        if not GIT_SHA_PATTERN.fullmatch(blob_sha):
            raise AppException(
                502, "github_invalid_response", "GitHub returned an invalid blob ID."
            )
        result = await self.get_json(
            f"{self._repository_path(owner, repository)}/git/blobs/{blob_sha}"
        )
        if not isinstance(result, dict) or result.get("encoding") != "base64":
            raise AppException(502, "github_invalid_response", "GitHub returned invalid file data.")
        try:
            encoded_content = result.get("content", "")
            if not isinstance(encoded_content, str):
                raise ValueError("Invalid base64 content")
            content = base64.b64decode("".join(encoded_content.split()), validate=True)
        except (ValueError, TypeError) as exc:
            raise AppException(
                502, "github_invalid_response", "GitHub returned invalid file data."
            ) from exc
        if len(content) > self.settings.max_file_bytes:
            raise AppException(
                413, "file_size_limit_exceeded", "Repository file exceeds the configured limit."
            )
        return content

    @staticmethod
    def _repository_path(owner: str, repository: str) -> str:
        return f"/repos/{quote(owner, safe='')}/{quote(repository, safe='')}"

    def _backoff_delay(self, attempt: int) -> float:
        return min(
            0.25 * (2**attempt),
            self.settings.github_retry_max_delay_seconds,
        )

    def _retry_delay(self, headers: httpx.Headers) -> float:
        retry_after = headers.get("Retry-After")
        if retry_after and retry_after.isdecimal():
            return min(float(retry_after), self.settings.github_retry_max_delay_seconds)
        reset_time = headers.get("X-RateLimit-Reset")
        if reset_time and reset_time.isdecimal():
            import time

            remaining = max(0.0, float(reset_time) - time.time())
            return min(remaining, self.settings.github_retry_max_delay_seconds)
        return self.settings.github_retry_max_delay_seconds


def create_github_client(settings: Settings) -> GitHubClient:
    return GitHubClient(settings)
