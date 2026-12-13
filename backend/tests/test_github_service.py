import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.exceptions import AppException
from app.services.github_service import GitHubClient, validate_github_repository_url


@pytest.mark.parametrize(
    ("url", "owner", "repository", "canonical"),
    [
        (
            "https://github.com/Octo/Repo",
            "Octo",
            "Repo",
            "https://github.com/octo/repo",
        ),
        (
            "https://github.com/Octo/Repo.git/",
            "Octo",
            "Repo",
            "https://github.com/octo/repo",
        ),
        (
            "https://github.com/owner-name/repo.name_2",
            "owner-name",
            "repo.name_2",
            "https://github.com/owner-name/repo.name_2",
        ),
    ],
)
def test_github_repository_url_is_canonicalized(
    url: str, owner: str, repository: str, canonical: str
) -> None:
    parsed = validate_github_repository_url(url)

    assert (parsed.owner, parsed.repository, parsed.canonical_url) == (
        owner,
        repository,
        canonical,
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/owner/repo",
        "https://github.com.evil.example/owner/repo",
        "https://github.com@evil.example/owner/repo",
        "https://evil.example@github.com/owner/repo",
        "https://github.com:444/owner/repo",
        "https://github.com/owner/repo/tree/main",
        "https://github.com/owner/repo?redirect=https://evil.example",
        "https://github.com/owner/repo#fragment",
        "https://github.com/owner/%2e%2e",
        "https://github.com/owner/../repo",
        "https://github.com//repo",
        "ssh://git@github.com/owner/repo.git",
        " https://github.com/owner/repo",
    ],
)
def test_invalid_or_suspicious_github_urls_are_rejected(url: str) -> None:
    with pytest.raises(ValueError):
        validate_github_repository_url(url)


def _settings(**kwargs) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url="sqlite://",
        allowed_hosts=["testserver"],
        github_max_retries=1,
        github_retry_max_delay_seconds=0.01,
        **kwargs,
    )


@pytest.mark.anyio
async def test_rate_limit_retries_without_following_external_redirects() -> None:
    calls = []

    async def no_wait(_delay: float) -> None:
        return None

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"ok": True})

    client = GitHubClient(_settings(), transport=httpx.MockTransport(handler), sleep=no_wait)
    try:
        response = await client.get_json("/repos/example/repo")
    finally:
        await client.aclose()

    assert response == {"ok": True}
    assert len(calls) == 2
    assert all(request.url.host == "api.github.com" for request in calls)


@pytest.mark.anyio
async def test_rate_limit_is_reported_after_bounded_retries() -> None:
    calls = 0

    async def no_wait(_delay: float) -> None:
        return None

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(403, headers={"X-RateLimit-Remaining": "0"})

    client = GitHubClient(_settings(), transport=httpx.MockTransport(handler), sleep=no_wait)
    try:
        with pytest.raises(AppException) as raised:
            await client.get_json("/repos/example/repo")
    finally:
        await client.aclose()

    assert raised.value.status_code == 429
    assert raised.value.code == "github_rate_limited"
    assert calls == 2


@pytest.mark.anyio
async def test_github_token_is_sent_only_to_fixed_api_host() -> None:
    received = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(
            302,
            headers={"Location": "http://169.254.169.254/latest/meta-data/"},
        )

    client = GitHubClient(
        _settings(github_token=SecretStr("test-token")),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(AppException) as raised:
            await client.get_json("/repos/example/repo")
    finally:
        await client.aclose()

    assert raised.value.code == "github_redirect_rejected"
    assert len(received) == 1
    assert received[0].url.host == "api.github.com"
    assert received[0].headers["Authorization"] == "Bearer test-token"


@pytest.mark.anyio
async def test_github_timeout_returns_gateway_timeout() -> None:
    async def no_wait(_delay: float) -> None:
        return None

    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("upstream timed out")

    client = GitHubClient(_settings(), transport=httpx.MockTransport(handler), sleep=no_wait)
    try:
        with pytest.raises(AppException) as raised:
            await client.get_json("/repos/example/repo")
    finally:
        await client.aclose()

    assert raised.value.status_code == 504
    assert raised.value.code == "github_timeout"
