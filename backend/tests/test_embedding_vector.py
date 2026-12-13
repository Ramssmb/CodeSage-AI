from uuid import uuid4

import numpy as np
import pytest

from app.core.config import Settings
from app.core.exceptions import AppException
from app.services.embedding_service import EmbeddingService, FastEmbedProvider
from app.services.vector_store import FaissVectorStore


class FakeEmbeddingProvider:
    model_name = "test/local-model"
    model_version = "1"

    def __init__(self) -> None:
        self.document_batches: list[list[str]] = []

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        self.document_batches.append(texts)
        return np.asarray([[len(text), 1.0, 0.5] for text in texts], dtype=np.float32)

    def embed_query(self, query: str) -> np.ndarray:
        return np.asarray([[len(query), 1.0, 0.5]], dtype=np.float32)


def test_embedding_service_batches_and_normalizes_vectors() -> None:
    provider = FakeEmbeddingProvider()
    service = EmbeddingService(provider, batch_size=2)

    vectors = service.embed_documents(["a", "bb", "ccc"])

    assert [len(batch) for batch in provider.document_batches] == [2, 1]
    assert vectors.shape == (3, 3)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0)
    assert service.model_name == "test/local-model"
    assert service.model_version == "1"


def test_embedding_service_rejects_bad_dimensions_and_provider_failures() -> None:
    class InvalidProvider(FakeEmbeddingProvider):
        def embed_documents(self, texts: list[str]) -> np.ndarray:
            return np.asarray([[1.0, 2.0], [1.0, 2.0]])

    with pytest.raises(AppException) as raised:
        EmbeddingService(InvalidProvider()).embed_documents(["a"])
    assert raised.value.code == "embedding_dimensions_invalid"

    class FailedProvider(FakeEmbeddingProvider):
        def embed_query(self, query: str) -> np.ndarray:
            raise RuntimeError(f"failed while embedding {query}")

    with pytest.raises(AppException) as raised:
        EmbeddingService(FailedProvider()).embed_query("secret query")
    assert raised.value.code == "embedding_provider_unavailable"
    assert "secret query" not in raised.value.message


def test_fastembed_adapter_uses_configured_local_model_and_query_interface(monkeypatch) -> None:
    class FakeTextEmbedding:
        def __init__(self, model_name: str) -> None:
            assert model_name == "test/model"

        def embed(self, documents, batch_size: int):
            assert batch_size == 8
            return [np.asarray([1.0, 0.0], dtype=np.float32) for _ in documents]

        def query_embed(self, query: str):
            assert query == "find source"
            return [np.asarray([1.0, 0.0], dtype=np.float32)]

    monkeypatch.setattr("fastembed.TextEmbedding", FakeTextEmbedding)
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url="sqlite://",
        allowed_hosts=["testserver"],
        embedding_model="test/model",
        embedding_model_version="test-version",
        embedding_batch_size=8,
    )
    service = EmbeddingService(FastEmbedProvider(settings), batch_size=8)

    assert service.embed_documents(["source"]).shape == (1, 2)
    assert service.embed_query("find source").shape == (2,)


def test_faiss_index_persists_and_searches_within_repository(tmp_path) -> None:
    store = FaissVectorStore(str(tmp_path / "vectors"))
    first_repository, second_repository = uuid4(), uuid4()
    store.write_repository_index(
        first_repository,
        1,
        np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32),
    )
    store.write_repository_index(
        second_repository,
        1,
        np.asarray([[0.0, 1.0]], dtype=np.float32),
    )

    reloaded_store = FaissVectorStore(str(tmp_path / "vectors"))
    first_hits = reloaded_store.search_repository(
        first_repository,
        1,
        np.asarray([1.0, 0.0], dtype=np.float32),
        expected_count=2,
        expected_dimension=2,
        top_k=1,
    )
    second_hits = reloaded_store.search_repository(
        second_repository,
        1,
        np.asarray([1.0, 0.0], dtype=np.float32),
        expected_count=1,
        expected_dimension=2,
        top_k=1,
    )

    assert first_hits[0].ordinal == 0
    assert first_hits[0].score == pytest.approx(1.0)
    assert second_hits[0].ordinal == 0
    assert second_hits[0].score == pytest.approx(0.0)


def test_faiss_rejects_inconsistent_index_metadata(tmp_path) -> None:
    repository_id = uuid4()
    store = FaissVectorStore(str(tmp_path / "vectors"))
    store.write_repository_index(repository_id, 1, np.asarray([[1.0, 0.0]], dtype=np.float32))

    with pytest.raises(AppException) as raised:
        store.search_repository(
            repository_id,
            1,
            np.asarray([1.0, 0.0], dtype=np.float32),
            expected_count=2,
            expected_dimension=2,
            top_k=1,
        )
    assert raised.value.code == "vector_index_invalid"
