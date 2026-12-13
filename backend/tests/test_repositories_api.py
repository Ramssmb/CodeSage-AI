import base64
from collections.abc import AsyncIterator

import httpx

from app.api.dependencies import get_github_client
from app.core.config import Settings
from app.models.users import Repository
from app.services.github_service import GitHubClient

COMMIT_SHA = "a" * 40
SOURCE_SHA = "b" * 40
BINARY_SHA = "c" * 40
SOURCE = b"print('ok')\n"
BINARY = b"\x00\x01binary"


def _github_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/repos/octo/demo":
        return httpx.Response(
            200,
            json={
                "id": 12345,
                "name": "demo",
                "full_name": "octo/demo",
                "owner": {"login": "octo"},
                "private": False,
                "description": "A test repository",
                "default_branch": "main",
                "stargazers_count": 7,
                "forks_count": 2,
                "language": "Python",
                "updated_at": "2026-01-02T03:04:05Z",
            },
        )
    if path == "/repos/octo/demo/branches":
        return httpx.Response(
            200,
            json=[{"name": "main", "commit": {"sha": COMMIT_SHA}}],
        )
    if path == "/repos/octo/demo/commits":
        return httpx.Response(
            200,
            json=[
                {
                    "sha": COMMIT_SHA,
                    "commit": {
                        "message": "Initial commit\nDetails",
                        "author": {
                            "name": "Octo",
                            "date": "2026-01-02T03:04:05Z",
                        },
                    },
                }
            ],
        )
    if path == "/repos/octo/demo/branches/main":
        return httpx.Response(200, json={"commit": {"sha": COMMIT_SHA}})
    if path == f"/repos/octo/demo/git/trees/{COMMIT_SHA}":
        return httpx.Response(
            200,
            json={
                "truncated": False,
                "tree": [
                    {
                        "path": "src/app.py",
                        "type": "blob",
                        "mode": "100644",
                        "size": len(SOURCE),
                        "sha": SOURCE_SHA,
                    },
                    {
                        "path": "src/binary.py",
                        "type": "blob",
                        "mode": "100644",
                        "size": len(BINARY),
                        "sha": BINARY_SHA,
                    },
                    {
                        "path": "node_modules/ignored.js",
                        "type": "blob",
                        "mode": "100644",
                        "size": 20,
                        "sha": "d" * 40,
                    },
                    {
                        "path": "config/secrets.json",
                        "type": "blob",
                        "mode": "100644",
                        "size": 20,
                        "sha": "e" * 40,
                    },
                ],
            },
        )
    if path == f"/repos/octo/demo/git/blobs/{SOURCE_SHA}":
        return httpx.Response(
            200,
            json={
                "encoding": "base64",
                "content": base64.b64encode(SOURCE).decode(),
            },
        )
    if path == f"/repos/octo/demo/git/blobs/{BINARY_SHA}":
        return httpx.Response(
            200,
            json={
                "encoding": "base64",
                "content": base64.b64encode(BINARY).decode(),
            },
        )
    return httpx.Response(404, json={"message": "Not Found"})


async def _no_wait(_delay: float) -> None:
    return None


def _configure_mock_github(application, handler=_github_handler) -> None:
    settings: Settings = application.state.settings

    def create_client() -> GitHubClient:
        return GitHubClient(
            settings,
            transport=httpx.MockTransport(handler),
            sleep=_no_wait,
        )

    async def github_dependency() -> AsyncIterator[GitHubClient]:
        client = create_client()
        try:
            yield client
        finally:
            await client.aclose()

    application.state.github_client_factory = create_client
    application.dependency_overrides[get_github_client] = github_dependency


def test_repository_crud_and_ingestion_use_github_api(application, authenticated_client) -> None:
    client = authenticated_client
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _github_handler(request)

    _configure_mock_github(application, handler)
    created = client.post(
        "/api/repositories",
        json={"url": "https://github.com/Octo/Demo.git"},
    )

    assert created.status_code == 201
    repository = created.json()
    repository_id = repository["id"]
    assert repository["full_name"] == "octo/demo"
    assert repository["stars"] == 7
    assert repository["forks"] == 2
    assert repository["branches"] == [{"name": "main", "sha": COMMIT_SHA}]
    assert repository["recent_commits"][0]["message"] == "Initial commit"
    assert all(call.url.host == "api.github.com" for call in calls)

    duplicate = client.post(
        "/api/repositories",
        json={"url": "https://github.com/octo/demo"},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["id"] == repository_id
    assert len(calls) == 3

    listing = client.get("/api/repositories?limit=10&offset=0")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1

    detail = client.get(f"/api/repositories/{repository_id}")
    assert detail.status_code == 200
    assert detail.json()["github_repo_id"] == 12345

    started = client.post(f"/api/repositories/{repository_id}/ingest")
    assert started.status_code == 202
    assert started.json()["job_type"] == "ingestion"
    assert started.json()["status"] == "queued"

    status = client.get(f"/api/repositories/{repository_id}/status")
    assert status.status_code == 200
    assert status.json()["status"] == "completed"
    assert status.json()["progress"] == 100

    files = client.get(f"/api/repositories/{repository_id}/files")
    assert files.status_code == 200
    assert files.json()["total"] == 1
    metadata = files.json()["items"][0]
    assert metadata["path"] == "src/app.py"
    assert metadata["line_count"] == 1
    assert metadata["content_hash"]
    assert "content" not in metadata

    assert len(calls) == 7


def test_repository_creation_rejects_private_repository(application, authenticated_client) -> None:
    client = authenticated_client

    def private_repository(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/octo/demo":
            return httpx.Response(
                200,
                json={
                    "id": 12345,
                    "name": "demo",
                    "owner": {"login": "octo"},
                    "private": True,
                },
            )
        raise AssertionError("private repositories must be rejected before secondary API calls")

    _configure_mock_github(application, private_repository)
    response = client.post(
        "/api/repositories",
        json={"url": "https://github.com/octo/demo"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "private_repository_unsupported"


def test_repository_creation_returns_rate_limit_error(application, authenticated_client) -> None:
    client = authenticated_client
    calls = 0

    def rate_limited(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "0"})

    _configure_mock_github(application, rate_limited)
    response = client.post(
        "/api/repositories",
        json={"url": "https://github.com/octo/demo"},
    )

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "github_rate_limited"
    assert calls == application.state.settings.github_max_retries + 1


def test_failed_ingestion_records_a_safe_job_error(application, authenticated_client) -> None:
    client = authenticated_client

    def truncated_tree(request: httpx.Request) -> httpx.Response:
        if "/git/trees/" in request.url.path:
            return httpx.Response(200, json={"truncated": True, "tree": []})
        return _github_handler(request)

    _configure_mock_github(application, truncated_tree)
    created = client.post(
        "/api/repositories",
        json={"url": "https://github.com/octo/demo"},
    )
    repository_id = created.json()["id"]

    queued = client.post(f"/api/repositories/{repository_id}/ingest")
    assert queued.status_code == 202
    status = client.get(f"/api/repositories/{repository_id}/status")

    assert status.status_code == 200
    assert status.json()["status"] == "failed"
    assert status.json()["progress"] == 1
    assert status.json()["error_message"] == "Repository tree is too large for safe ingestion."


def test_failed_reingestion_preserves_last_successful_file_metadata(
    application, authenticated_client
) -> None:
    client = authenticated_client
    _configure_mock_github(application)
    created = client.post(
        "/api/repositories",
        json={"url": "https://github.com/octo/demo"},
    )
    repository_id = created.json()["id"]
    client.post(f"/api/repositories/{repository_id}/ingest")
    assert client.get(f"/api/repositories/{repository_id}/files").json()["total"] == 1

    def truncated_tree(request: httpx.Request) -> httpx.Response:
        if "/git/trees/" in request.url.path:
            return httpx.Response(200, json={"truncated": True, "tree": []})
        return _github_handler(request)

    _configure_mock_github(application, truncated_tree)
    client.post(f"/api/repositories/{repository_id}/ingest")

    assert client.get(f"/api/repositories/{repository_id}/status").json()["status"] == "failed"
    assert client.get(f"/api/repositories/{repository_id}/files").json()["total"] == 1


def test_invalid_repository_url_is_rejected_before_github_request(
    application, authenticated_client
) -> None:
    client = authenticated_client

    def unexpected_request(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("invalid URLs must not result in outbound requests")

    _configure_mock_github(application, unexpected_request)
    response = client.post(
        "/api/repositories",
        json={"url": "https://github.com.attacker.example/owner/repo"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"


def test_private_records_are_not_visible_through_public_api(
    application, authenticated_client
) -> None:
    client = authenticated_client
    with application.state.session_factory() as session:
        repository = Repository(
            github_repo_id=98765,
            full_name="octo/private",
            url="https://github.com/octo/private",
            visibility="private",
        )
        session.add(repository)
        session.commit()
        session.refresh(repository)
        repository_id = repository.id

    assert client.get("/api/repositories").json()["total"] == 0
    assert client.get(f"/api/repositories/{repository_id}").status_code == 404
    assert client.get(f"/api/repositories/{repository_id}/files").status_code == 404
    assert client.get(f"/api/repositories/{repository_id}/status").status_code == 404
    assert client.post(f"/api/repositories/{repository_id}/ingest").status_code == 404
