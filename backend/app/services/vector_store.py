import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

import numpy as np

from app.core.exceptions import AppException

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VectorHit:
    ordinal: int
    score: float


class VectorStore(Protocol):
    def write_repository_index(
        self, repository_id: UUID, version: int, vectors: np.ndarray
    ) -> Path: ...

    def search_repository(
        self,
        repository_id: UUID,
        version: int,
        vector: np.ndarray,
        *,
        expected_count: int,
        expected_dimension: int,
        top_k: int,
    ) -> list[VectorHit]: ...

    def remove_repository_index(self, repository_id: UUID, version: int) -> None: ...


class FaissVectorStore:
    def __init__(self, base_path: str) -> None:
        self.base_path = Path(base_path).expanduser().resolve()

    def write_repository_index(
        self,
        repository_id: UUID,
        version: int,
        vectors: np.ndarray,
    ) -> Path:
        import faiss

        vectors = np.ascontiguousarray(vectors, dtype=np.float32)
        if vectors.ndim != 2 or not vectors.shape[0] or not vectors.shape[1]:
            raise ValueError("A persisted FAISS index requires non-empty 2D vectors.")
        if not np.isfinite(vectors).all():
            raise ValueError("FAISS vectors must contain only finite numbers.")

        target = self._index_path(repository_id, version)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._assert_safe_path(target)
        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
            index = faiss.IndexFlatIP(vectors.shape[1])
            index.add(vectors)
            faiss.write_index(index, str(temporary))
            os.replace(temporary, target)
        except Exception as exc:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as cleanup_error:
                logger.warning(
                    "Temporary vector index cleanup failed",
                    extra={"error_type": type(cleanup_error).__name__},
                )
            logger.error(
                "Vector index persistence failed",
                extra={"error_type": type(exc).__name__},
            )
            raise AppException(
                503, "vector_index_persistence_failed", "Could not persist repository vectors."
            ) from None
        return target

    def search_repository(
        self,
        repository_id: UUID,
        version: int,
        vector: np.ndarray,
        *,
        expected_count: int,
        expected_dimension: int,
        top_k: int,
    ) -> list[VectorHit]:
        import faiss

        path = self._index_path(repository_id, version)
        self._assert_safe_path(path)
        if not path.is_file():
            raise AppException(
                503, "vector_index_missing", "Repository vector index is unavailable."
            )
        try:
            index = faiss.read_index(str(path))
        except Exception:
            raise AppException(
                503, "vector_index_invalid", "Repository vector index could not be loaded."
            ) from None
        if (
            index.metric_type != faiss.METRIC_INNER_PRODUCT
            or index.ntotal != expected_count
            or index.d != expected_dimension
        ):
            raise AppException(
                503, "vector_index_invalid", "Repository vector index metadata is inconsistent."
            )

        query = np.ascontiguousarray(vector.reshape(1, -1), dtype=np.float32)
        if query.shape[1] != expected_dimension or not np.isfinite(query).all():
            raise AppException(
                422, "embedding_dimensions_invalid", "Query embedding dimensions do not match."
            )
        scores, ordinals = index.search(query, min(top_k, expected_count))
        return [
            VectorHit(ordinal=int(ordinal), score=float(score))
            for ordinal, score in zip(ordinals[0], scores[0], strict=True)
            if ordinal >= 0 and np.isfinite(score)
        ]

    def remove_repository_index(self, repository_id: UUID, version: int) -> None:
        path = self._index_path(repository_id, version)
        self._assert_safe_path(path)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning(
                "Obsolete vector index cleanup failed",
                extra={"error_type": type(exc).__name__},
            )

    def _index_path(self, repository_id: UUID, version: int) -> Path:
        if version < 1:
            raise ValueError("Vector index versions begin at one.")
        return self.base_path / str(repository_id) / f"index-{version}.faiss"

    def _assert_safe_path(self, path: Path) -> None:
        try:
            path.resolve().relative_to(self.base_path)
        except ValueError:
            raise AppException(
                500, "vector_index_path_invalid", "Repository vector index path is invalid."
            ) from None
