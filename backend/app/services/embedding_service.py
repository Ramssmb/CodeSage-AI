import logging
import threading
from collections.abc import Sequence
from typing import Protocol

import numpy as np

from app.core.config import Settings
from app.core.exceptions import AppException

logger = logging.getLogger(__name__)


class EmbeddingProvider(Protocol):
    model_name: str
    model_version: str

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray: ...

    def embed_query(self, query: str) -> np.ndarray: ...


class FastEmbedProvider:
    def __init__(self, settings: Settings) -> None:
        self.model_name = settings.embedding_model
        self.model_version = settings.embedding_model_version
        self.batch_size = settings.embedding_batch_size
        self._model = None
        self._model_lock = threading.Lock()

    def _get_model(self):
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    from fastembed import TextEmbedding

                    self._model = TextEmbedding(model_name=self.model_name)
        return self._model

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        model = self._get_model()
        vectors = list(model.embed(list(texts), batch_size=self.batch_size))
        return np.asarray(vectors, dtype=np.float32)

    def embed_query(self, query: str) -> np.ndarray:
        model = self._get_model()
        query_embed = getattr(model, "query_embed", None)
        vectors = (
            list(query_embed(query))
            if callable(query_embed)
            else list(model.embed([query], batch_size=1))
        )
        return np.asarray(vectors, dtype=np.float32)


class EmbeddingService:
    def __init__(self, provider: EmbeddingProvider, batch_size: int = 32) -> None:
        self.provider = provider
        self.batch_size = batch_size
        self.model_name = provider.model_name
        self.model_version = provider.model_version

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        batches: list[np.ndarray] = []
        expected_dimension: int | None = None
        for offset in range(0, len(texts), self.batch_size):
            batch = texts[offset : offset + self.batch_size]
            try:
                vectors = np.asarray(self.provider.embed_documents(batch), dtype=np.float32)
            except Exception as exc:
                logger.error(
                    "Embedding provider failed",
                    extra={"error_type": type(exc).__name__},
                )
                raise AppException(
                    503, "embedding_provider_unavailable", "Local embedding generation failed."
                ) from None
            vectors = self._validate_vectors(vectors, len(batch), expected_dimension)
            expected_dimension = vectors.shape[1]
            batches.append(vectors)
        return np.concatenate(batches, axis=0)

    def embed_query(self, query: str, expected_dimension: int | None = None) -> np.ndarray:
        try:
            vectors = np.asarray(self.provider.embed_query(query), dtype=np.float32)
        except Exception as exc:
            logger.error(
                "Embedding provider failed",
                extra={"error_type": type(exc).__name__},
            )
            raise AppException(
                503, "embedding_provider_unavailable", "Local embedding generation failed."
            ) from None
        return self._validate_vectors(vectors, 1, expected_dimension)[0]

    @staticmethod
    def _validate_vectors(
        vectors: np.ndarray,
        expected_rows: int,
        expected_dimension: int | None = None,
    ) -> np.ndarray:
        if (
            vectors.ndim != 2
            or vectors.shape[0] != expected_rows
            or vectors.shape[1] < 1
            or (expected_dimension is not None and vectors.shape[1] != expected_dimension)
            or not np.isfinite(vectors).all()
        ):
            raise AppException(
                502,
                "embedding_dimensions_invalid",
                "Embedding provider returned invalid vectors or dimensions.",
            )
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if np.any(norms == 0):
            raise AppException(
                502,
                "embedding_vectors_invalid",
                "Embedding provider returned a zero-length vector.",
            )
        normalized = vectors / norms
        return np.ascontiguousarray(normalized, dtype=np.float32)
