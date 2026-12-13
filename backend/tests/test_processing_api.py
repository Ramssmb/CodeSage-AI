import base64
import hashlib
import uuid

import httpx
import numpy as np

from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.users import Repository, RepositoryMembership
from app.services.github_service import GitHubClient

COMMIT = "a" * 40
BLOB = "b" * 40


class FakeEmbeddingProvider:
    model_name = "test/local"
    model_version = "1"

    def __init__(self) -> None:
        self.document_calls = 0
        self.query_calls = 0

    @staticmethod
    def _vector(text: str) -> list[float]:
        lower = text.lower()
        terms = ("parse", "database", "http", "render", "source", "query")
        return [lower.count(term) + 0.01 for term in terms]

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        self.document_calls += 1
        return np.asarray([self._vector(text) for text in texts], dtype=np.float32)

    def embed_query(self, query: str) -> np.ndarray:
        self.query_calls += 1
        return np.asarray([self._vector(query)], dtype=np.float32)


def _seed_repository(
    application, *, name: str, source: bytes | None, user_id: uuid.UUID
) -> uuid.UUID:
    repository_id = uuid.uuid4()
    with application.state.session_factory() as session:
        repository = Repository(
            id=repository_id,
            github_repo_id=int(repository_id.int % 1_000_000_000),
            full_name=f"octo/{name}",
            url=f"https://github.com/octo/{name}",
            default_branch="main",
            visibility="public",
        )
        session.add(repository)
        session.flush()
        session.add(RepositoryMembership(user_id=user_id, repository_id=repository_id))
        session.add(
            AnalysisJob(
                repository_id=repository_id,
                job_type="ingestion",
                status="completed",
                progress=100,
            )
        )
        if source is not None:
            session.add(
                RepositoryFile(
                    repository_id=repository_id,
                    commit_sha=COMMIT,
                    path="src/parser.py",
                    blob_sha=BLOB,
                    size_bytes=len(source),
                    language="Python",
                    line_count=source.count(b"\n"),
                    content_hash=hashlib.sha256(source).hexdigest(),
                )
            )
        session.commit()
    return repository_id


def _configure_processing(
    application,
    source: bytes,
    provider: FakeEmbeddingProvider,
    sources_by_repository: dict[str, bytes] | None = None,
) -> None:
    settings = application.state.settings

    def handler(request: httpx.Request) -> httpx.Response:
        path_parts = request.url.path.split("/")
        repository_name = path_parts[3] if len(path_parts) > 3 else ""
        content = (sources_by_repository or {}).get(repository_name, source)
        return httpx.Response(
            200,
            json={
                "encoding": "base64",
                "content": base64.b64encode(content).decode(),
            },
        )

    application.state.github_client_factory = lambda: GitHubClient(
        settings,
        transport=httpx.MockTransport(handler),
    )
    application.state.embedding_provider_factory = lambda: provider


SOURCE = b"# parser module\n\ndef parse_value(value):\n    return value\n"


def test_processing_endpoints_fetch_chunk_embed_search_and_retrieve(
    application, authenticated_client
) -> None:
    client = authenticated_client
    provider = FakeEmbeddingProvider()
    _configure_processing(application, SOURCE, provider)
    repository_id = _seed_repository(
        application, name="repo", source=SOURCE, user_id=client.authenticated_user_id
    )

    queued = client.post(f"/api/repositories/{repository_id}/process")

    assert queued.status_code == 202
    assert queued.json()["job_type"] == "processing"
    status = client.get(f"/api/repositories/{repository_id}/processing-status")
    assert status.json()["status"] == "completed"
    assert status.json()["progress"] == 100

    chunks = client.get(f"/api/repositories/{repository_id}/chunks")
    assert chunks.status_code == 200
    assert chunks.json()["total"] == 2
    chunk = next(
        item for item in chunks.json()["items"] if "def parse_value" in item["source_text"]
    )
    assert chunk["file_path"] == "src/parser.py"
    assert chunk["start_line"] == 3
    assert chunk["end_line"] == 4
    assert (
        chunk["content_hash"]
        == hashlib.sha256(b"def parse_value(value):\n    return value").hexdigest()
    )

    results = client.post(
        f"/api/repositories/{repository_id}/search",
        json={"query": "parse value", "top_k": 3},
    )
    assert results.status_code == 200
    assert results.json()["total"] >= 1
    assert results.json()["items"][0]["repository_id"] == str(repository_id)
    assert results.json()["items"][0]["file_path"] == "src/parser.py"
    assert results.json()["items"][0]["score"] > 0.9


def test_processing_reuses_cached_embeddings(application, authenticated_client) -> None:
    client = authenticated_client
    provider = FakeEmbeddingProvider()
    _configure_processing(application, SOURCE, provider)
    repository_id = _seed_repository(
        application, name="cached", source=SOURCE, user_id=client.authenticated_user_id
    )

    first = client.post(f"/api/repositories/{repository_id}/process")
    assert first.status_code == 202
    assert provider.document_calls == 1
    second = client.post(f"/api/repositories/{repository_id}/process")

    assert second.status_code == 202
    assert provider.document_calls == 1
    assert client.get(f"/api/repositories/{repository_id}/processing-status").json()["status"] == (
        "completed"
    )


def test_processing_indexes_and_searches_repositories_independently(
    application, authenticated_client
) -> None:
    client = authenticated_client
    provider = FakeEmbeddingProvider()
    second_source = b"def database_query():\n    return 'database'\n"
    _configure_processing(
        application,
        SOURCE,
        provider,
        {"first": SOURCE, "second": second_source},
    )
    first_id = _seed_repository(
        application, name="first", source=SOURCE, user_id=client.authenticated_user_id
    )
    second_id = _seed_repository(
        application, name="second", source=second_source, user_id=client.authenticated_user_id
    )

    assert client.post(f"/api/repositories/{first_id}/process").status_code == 202
    assert client.post(f"/api/repositories/{second_id}/process").status_code == 202
    first_results = client.post(
        f"/api/repositories/{first_id}/search",
        json={"query": "database query"},
    ).json()
    second_results = client.post(
        f"/api/repositories/{second_id}/search",
        json={"query": "database query"},
    ).json()

    assert {item["repository_id"] for item in first_results["items"]} == {str(first_id)}
    assert {item["repository_id"] for item in second_results["items"]} == {str(second_id)}


def test_empty_repository_completes_without_loading_embeddings(
    application, authenticated_client
) -> None:
    client = authenticated_client
    provider = FakeEmbeddingProvider()
    _configure_processing(application, SOURCE, provider)
    repository_id = _seed_repository(
        application, name="empty", source=None, user_id=client.authenticated_user_id
    )

    assert client.post(f"/api/repositories/{repository_id}/process").status_code == 202
    assert client.get(f"/api/repositories/{repository_id}/processing-status").json()["status"] == (
        "completed"
    )
    assert client.get(f"/api/repositories/{repository_id}/chunks").json()["total"] == 0
    results = client.post(
        f"/api/repositories/{repository_id}/search",
        json={"query": "anything"},
    )
    assert results.status_code == 200
    assert results.json()["items"] == []
    assert provider.document_calls == provider.query_calls == 0


def test_binary_blob_is_skipped_during_source_processing(application, authenticated_client) -> None:
    client = authenticated_client
    provider = FakeEmbeddingProvider()
    binary = b"\x00\x01\x02"
    _configure_processing(application, binary, provider)
    repository_id = _seed_repository(
        application, name="binary", source=binary, user_id=client.authenticated_user_id
    )

    assert client.post(f"/api/repositories/{repository_id}/process").status_code == 202
    status = client.get(f"/api/repositories/{repository_id}/processing-status").json()

    assert status["status"] == "completed"
    assert client.get(f"/api/repositories/{repository_id}/chunks").json()["total"] == 0
    assert provider.document_calls == 0


def test_embedding_failure_sets_safe_processing_error(application, authenticated_client) -> None:
    client = authenticated_client

    class FailedProvider(FakeEmbeddingProvider):
        def embed_documents(self, texts: list[str]) -> np.ndarray:
            raise RuntimeError(f"failed while embedding {texts[0]}")

    provider = FailedProvider()
    _configure_processing(application, SOURCE, provider)
    repository_id = _seed_repository(
        application, name="embed-failure", source=SOURCE, user_id=client.authenticated_user_id
    )

    assert client.post(f"/api/repositories/{repository_id}/process").status_code == 202
    status = client.get(f"/api/repositories/{repository_id}/processing-status").json()

    assert status["status"] == "failed"
    assert status["error_message"] == "Local embedding generation failed."
    assert "parser module" not in status["error_message"]


def test_processing_requires_ingestion_and_valid_search_queries(
    application, authenticated_client
) -> None:
    client = authenticated_client
    repository_id = uuid.uuid4()
    with application.state.session_factory() as session:
        session.add(
            Repository(
                id=repository_id,
                github_repo_id=12345,
                full_name="octo/not-ingested",
                url="https://github.com/octo/not-ingested",
                visibility="public",
            )
        )
        session.commit()
        session.add(
            RepositoryMembership(
                user_id=client.authenticated_user_id,
                repository_id=repository_id,
            )
        )
        session.commit()

    response = client.post(f"/api/repositories/{repository_id}/process")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "repository_not_ingested"
    invalid_query = client.post(
        f"/api/repositories/{repository_id}/search",
        json={"query": "   "},
    )
    assert invalid_query.status_code == 422


def test_source_revision_mismatch_fails_without_exposing_code(
    application, authenticated_client
) -> None:
    client = authenticated_client
    provider = FakeEmbeddingProvider()
    _configure_processing(application, SOURCE, provider)
    repository_id = _seed_repository(
        application, name="changed", source=SOURCE, user_id=client.authenticated_user_id
    )
    client.post(f"/api/repositories/{repository_id}/process")

    _configure_processing(application, b"def changed():\n    return 'new source'\n", provider)
    client.post(f"/api/repositories/{repository_id}/process")
    status = client.get(f"/api/repositories/{repository_id}/processing-status").json()

    assert status["status"] == "failed"
    assert status["error_message"] == (
        "A source file no longer matches the successfully ingested revision."
    )
    assert "new source" not in status["error_message"]
    assert client.get(f"/api/repositories/{repository_id}/chunks").json()["total"] == 2
