import httpx
import pytest
from frontend.services.api_client import ApiError, RepoSageClient


def _response(method: str, url: str, *, status_code: int = 200, json_data=None) -> httpx.Response:
    request = httpx.Request(method, url)
    return httpx.Response(status_code, json=json_data, request=request)


def test_api_client_adds_bearer_auth_and_centralizes_response_errors(monkeypatch) -> None:
    seen = {}

    def request(method, url, **kwargs):
        seen.update(method=method, url=url, **kwargs)
        return _response(method, url, json_data={"items": [1], "total": 1})

    monkeypatch.setattr(httpx, "request", request)
    client = RepoSageClient("http://api.test/api", "token-value")

    response = client.request("GET", "/repositories", params={"limit": 1})

    assert response == {"items": [1], "total": 1}
    assert seen["headers"]["Authorization"] == "Bearer token-value"
    assert seen["timeout"] == 60
    assert seen["follow_redirects"] is False


def test_api_client_handles_expired_auth_and_timeout(monkeypatch) -> None:
    expired = []

    def unauthorized(method, url, **_kwargs):
        return _response(
            method,
            url,
            status_code=401,
            json_data={"error": {"message": "expired"}},
        )

    monkeypatch.setattr(httpx, "request", unauthorized)
    client = RepoSageClient(
        "http://api.test/api",
        "expired",
        on_unauthorized=lambda: expired.append(True),
    )
    with pytest.raises(ApiError, match="Sign in again") as error:
        client.current_user()
    assert error.value.status_code == 401
    assert expired == [True]

    def timeout(*_args, **_kwargs):
        raise httpx.TimeoutException("secret request details")

    monkeypatch.setattr(httpx, "request", timeout)
    with pytest.raises(ApiError, match="request timed out") as error:
        RepoSageClient("http://api.test/api").current_user()
    assert error.value.__str__() == "The RepoSage API request timed out."


def test_api_client_paginates_repository_lists_and_downloads(monkeypatch) -> None:
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url.endswith("/repositories"):
            offset = kwargs["params"]["offset"]
            items = (
                [{"id": str(index)} for index in range(offset, min(offset + 100, 101))]
                if offset < 101
                else []
            )
            return _response(
                method,
                url,
                json_data={
                    "items": items,
                    "total": 101,
                },
            )
        return httpx.Response(
            200,
            content=b"pytest draft",
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx, "request", request)
    client = RepoSageClient("http://api.test/api", "user-token")

    repositories = client.repositories()
    download = client.download_generated_test("test-id")

    assert len(repositories) == 101
    assert repositories[0] == {"id": "0"}
    assert repositories[-1] == {"id": "100"}
    assert [call[2]["params"]["offset"] for call in calls[:2]] == [0, 100]
    assert download == b"pytest draft"
    assert calls[-1][2]["headers"]["Authorization"] == "Bearer user-token"


def test_api_client_supports_logout_and_report_endpoints(monkeypatch) -> None:
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url.endswith("/auth/logout"):
            return _response(method, url, status_code=204)
        if url.endswith("/reports") and method == "GET":
            return _response(method, url, json_data={"items": [], "total": 0})
        if url.endswith("/reports"):
            return _response(method, url, json_data={"id": "report-id", "format": "pdf"})
        return httpx.Response(
            200,
            content=b"%PDF-report",
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(httpx, "request", request)
    client = RepoSageClient("http://api.test/api", "user-token")

    assert client.logout() is None
    assert client.reports() == []
    assert client.create_report("repository-id", "pdf") == {
        "id": "report-id",
        "format": "pdf",
    }
    assert client.download_report("report-id") == b"%PDF-report"
    assert [call[1].removeprefix("http://api.test/api") for call in calls] == [
        "/auth/logout",
        "/reports",
        "/reports",
        "/reports/report-id/download",
    ]
