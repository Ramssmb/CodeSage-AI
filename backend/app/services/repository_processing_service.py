import asyncio
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import AppException
from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.base import utc_now
from app.models.processing import CodeChunk, EmbeddingCache, RepositoryVectorIndex
from app.models.users import Repository
from app.services.chunking_service import CodeChunkDraft, chunk_source
from app.services.code_processing_service import detect_language
from app.services.embedding_service import EmbeddingProvider, EmbeddingService
from app.services.github_service import (
    GitHubClient,
    GitHubRepositoryURL,
    validate_github_repository_url,
)
from app.services.repository_ingestion_service import (
    contains_high_confidence_secret,
    decode_text_content,
)
from app.services.vector_store import VectorStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessingFile:
    path: str
    blob_sha: str
    content_hash: str
    commit_sha: str


@dataclass(frozen=True)
class ProcessedFile:
    chunks: list[CodeChunkDraft]
    bytes_read: int


def _set_progress(session_factory: sessionmaker[Session], job_id: UUID, progress: int) -> None:
    with session_factory() as session:
        job = session.get(AnalysisJob, job_id)
        if job is not None and job.status == "running":
            job.progress = min(max(progress, 1), 99)
            session.commit()


async def _read_and_chunk_file(
    github: GitHubClient,
    owner: str,
    repository: str,
    semaphore: asyncio.Semaphore,
    file: ProcessingFile,
    settings: Settings,
) -> ProcessedFile:
    async with semaphore:
        content = await github.get_blob(owner, repository, file.blob_sha)
    if hashlib.sha256(content).hexdigest() != file.content_hash:
        raise AppException(
            409,
            "repository_source_changed",
            "A source file no longer matches the successfully ingested revision.",
        )
    text = decode_text_content(content)
    if text is None:
        return ProcessedFile(chunks=[], bytes_read=len(content))
    if contains_high_confidence_secret(text):
        return ProcessedFile(chunks=[], bytes_read=len(content))
    chunks = await asyncio.to_thread(
        chunk_source,
        text,
        file.path,
        max_chars=settings.max_chunk_chars,
        overlap_lines=settings.chunk_overlap_lines,
    )
    return ProcessedFile(chunks=chunks, bytes_read=len(content))


def _load_embedding_cache(
    session_factory: sessionmaker[Session],
    repository_id: UUID,
    hashes: list[str],
    model_name: str,
    model_version: str,
) -> dict[str, np.ndarray]:
    if not hashes:
        return {}
    cached: dict[str, np.ndarray] = {}
    with session_factory() as session:
        for offset in range(0, len(hashes), 500):
            batch = hashes[offset : offset + 500]
            rows = session.scalars(
                select(EmbeddingCache).where(
                    EmbeddingCache.repository_id == repository_id,
                    EmbeddingCache.model_name == model_name,
                    EmbeddingCache.model_version == model_version,
                    EmbeddingCache.content_hash.in_(batch),
                )
            )
            for record in rows:
                if (
                    record.dimensions > 8_192
                    or record.dimensions < 1
                    or len(record.vector_data) != record.dimensions * 4
                ):
                    raise AppException(
                        503, "embedding_cache_invalid", "A cached embedding is invalid."
                    )
                vector = np.frombuffer(record.vector_data, dtype=np.float32)
                norm = float(np.linalg.norm(vector)) if len(vector) else 0.0
                if (
                    len(vector) != record.dimensions
                    or not len(vector)
                    or not np.isfinite(vector).all()
                    or not np.isclose(norm, 1.0, rtol=1e-4, atol=1e-4)
                ):
                    raise AppException(
                        503, "embedding_cache_invalid", "A cached embedding is invalid."
                    )
                cached[record.content_hash] = vector.copy()
    return cached


def _latest_ingestion_is_complete(session: Session, repository_id: UUID) -> bool:
    job = session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.repository_id == repository_id,
            AnalysisJob.job_type == "ingestion",
        )
        .order_by(AnalysisJob.created_at.desc())
        .limit(1)
    )
    return job is not None and job.status == "completed"


async def run_processing_job(
    session_factory: sessionmaker[Session],
    github_client_factory: Callable[[], GitHubClient],
    embedding_provider_factory: Callable[[], EmbeddingProvider],
    vector_store_factory: Callable[[], VectorStore],
    settings: Settings,
    repository_id: UUID,
    job_id: UUID,
) -> None:
    new_index_version: int | None = None
    index_committed = False
    vector_store: VectorStore | None = None
    try:
        vector_store = vector_store_factory()
        with session_factory() as session:
            job = session.get(AnalysisJob, job_id)
            repository = session.get(Repository, repository_id)
            if (
                job is None
                or repository is None
                or job.status != "queued"
                or job.job_type != "processing"
            ):
                return
            if repository.visibility != "public":
                raise AppException(
                    403,
                    "private_repository_unsupported",
                    "Private repository processing is disabled until authorization is implemented.",
                )
            if not _latest_ingestion_is_complete(session, repository_id):
                raise AppException(
                    409,
                    "repository_not_ingested",
                    "Complete repository ingestion before processing source files.",
                )
            parsed_url: GitHubRepositoryURL = validate_github_repository_url(repository.url)
            repository_owner = parsed_url.owner
            repository_name = parsed_url.repository
            repository_files = list(
                session.scalars(
                    select(RepositoryFile)
                    .where(RepositoryFile.repository_id == repository_id)
                    .order_by(RepositoryFile.path)
                )
            )
            files: list[ProcessingFile] = []
            for file in repository_files:
                language = detect_language(file.path)
                if language is not None:
                    if not file.blob_sha or not file.content_hash:
                        raise AppException(
                            409,
                            "repository_file_metadata_incomplete",
                            "A supported source file is missing required ingestion metadata.",
                        )
                    files.append(
                        ProcessingFile(
                            path=file.path,
                            blob_sha=file.blob_sha,
                            content_hash=file.content_hash,
                            commit_sha=file.commit_sha,
                        )
                    )
            if len(files) > settings.max_repository_files:
                raise AppException(
                    413,
                    "repository_file_limit_exceeded",
                    "Repository has more source files than the configured processing limit.",
                )
            total_source_bytes = sum(file.size_bytes for file in repository_files)
            if total_source_bytes > settings.max_repository_bytes:
                raise AppException(
                    413,
                    "repository_size_limit_exceeded",
                    "Repository source files exceed the configured processing limit.",
                )
            old_index = session.get(RepositoryVectorIndex, repository_id)
            old_index_version = old_index.index_version if old_index is not None else None
            new_index_version = (old_index_version or 0) + 1
            job.status = "running"
            job.progress = 1
            job.started_at = utc_now()
            session.commit()

        github = github_client_factory()
        try:
            semaphore = asyncio.Semaphore(settings.max_processing_concurrency)
            processed_files: list[ProcessedFile] = []
            total_bytes_read = 0
            total_files = len(files)
            for offset in range(0, total_files, settings.processing_batch_size):
                batch = files[offset : offset + settings.processing_batch_size]
                outcomes = await asyncio.gather(
                    *(
                        _read_and_chunk_file(
                            github,
                            repository_owner,
                            repository_name,
                            semaphore,
                            file,
                            settings,
                        )
                        for file in batch
                    ),
                    return_exceptions=True,
                )
                for outcome in outcomes:
                    if isinstance(outcome, BaseException):
                        raise outcome
                    total_bytes_read += outcome.bytes_read
                    if total_bytes_read > settings.max_repository_bytes:
                        raise AppException(
                            413,
                            "repository_size_limit_exceeded",
                            "Repository source files exceed the configured processing limit.",
                        )
                    processed_files.append(outcome)
                progress = 5 + int(min(offset + len(batch), total_files) * 55 / max(total_files, 1))
                _set_progress(session_factory, job_id, progress)
        finally:
            await github.aclose()

        drafts = [chunk for result in processed_files for chunk in result.chunks]
        if len(drafts) > settings.max_processing_chunks:
            raise AppException(
                413,
                "repository_chunk_limit_exceeded",
                "Repository produces more code chunks than the configured processing limit.",
            )
        commit_shas = {file.commit_sha for file in repository_files}
        if len(commit_shas) > 1:
            raise AppException(
                409,
                "repository_revision_inconsistent",
                "Ingested file metadata refers to more than one repository revision.",
            )
        commit_sha = next(iter(commit_shas), None)

        provider = embedding_provider_factory()
        embedding_service = EmbeddingService(provider, settings.embedding_batch_size)
        unique_hashes = list(dict.fromkeys(chunk.content_hash for chunk in drafts))
        vectors_by_hash = _load_embedding_cache(
            session_factory,
            repository_id,
            unique_hashes,
            embedding_service.model_name,
            embedding_service.model_version,
        )
        missing_hashes = [
            content_hash for content_hash in unique_hashes if content_hash not in vectors_by_hash
        ]
        first_chunk_by_hash = {
            chunk.content_hash: chunk for chunk in drafts if chunk.content_hash in missing_hashes
        }
        new_cache_rows: list[EmbeddingCache] = []
        expected_dimension = len(next(iter(vectors_by_hash.values()))) if vectors_by_hash else None
        if expected_dimension is not None and any(
            len(vector) != expected_dimension for vector in vectors_by_hash.values()
        ):
            raise AppException(
                503, "embedding_cache_invalid", "Cached embeddings have inconsistent dimensions."
            )
        for offset in range(0, len(missing_hashes), settings.embedding_batch_size):
            batch_hashes = missing_hashes[offset : offset + settings.embedding_batch_size]
            texts = [first_chunk_by_hash[content_hash].source_text for content_hash in batch_hashes]
            vectors = await asyncio.to_thread(embedding_service.embed_documents, texts)
            if expected_dimension is None:
                expected_dimension = vectors.shape[1]
            elif vectors.shape[1] != expected_dimension:
                raise AppException(
                    502,
                    "embedding_dimensions_invalid",
                    "Embedding provider returned inconsistent vector dimensions.",
                )
            for content_hash, vector in zip(batch_hashes, vectors, strict=True):
                vectors_by_hash[content_hash] = vector
                new_cache_rows.append(
                    EmbeddingCache(
                        repository_id=repository_id,
                        content_hash=content_hash,
                        model_name=embedding_service.model_name,
                        model_version=embedding_service.model_version,
                        dimensions=len(vector),
                        vector_data=vector.tobytes(),
                    )
                )
            _set_progress(
                session_factory,
                job_id,
                65
                + int(
                    min(offset + len(batch_hashes), len(missing_hashes))
                    * 30
                    / max(len(missing_hashes), 1)
                ),
            )

        if drafts:
            dimension = expected_dimension
            if dimension is None:
                raise AppException(
                    503, "embedding_cache_invalid", "Cached embeddings are unavailable."
                )
            vectors = np.stack([vectors_by_hash[chunk.content_hash] for chunk in drafts])
            if vectors.shape != (len(drafts), dimension):
                raise AppException(
                    502, "embedding_dimensions_invalid", "Embedding dimensions are inconsistent."
                )
            await asyncio.to_thread(
                vector_store.write_repository_index,
                repository_id,
                new_index_version,
                vectors,
            )
        else:
            dimension = 0

        with session_factory.begin() as session:
            current_index = session.get(RepositoryVectorIndex, repository_id)
            current_version = current_index.index_version if current_index is not None else None
            if current_version != old_index_version:
                raise AppException(
                    409,
                    "processing_conflict",
                    "Repository processing changed while this job was running.",
                )
            session.execute(delete(CodeChunk).where(CodeChunk.repository_id == repository_id))
            session.execute(
                delete(EmbeddingCache).where(EmbeddingCache.repository_id == repository_id)
            )
            session.add_all(
                CodeChunk(
                    repository_id=repository_id,
                    commit_sha=commit_sha,
                    file_path=chunk.file_path,
                    language=chunk.language,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    vector_ordinal=ordinal,
                    source_text=chunk.source_text,
                    content_hash=chunk.content_hash,
                )
                for ordinal, chunk in enumerate(drafts)
            )
            session.add_all(new_cache_rows)
            newly_cached_hashes = {record.content_hash for record in new_cache_rows}
            for content_hash, vector in vectors_by_hash.items():
                if content_hash not in newly_cached_hashes:
                    session.add(
                        EmbeddingCache(
                            repository_id=repository_id,
                            content_hash=content_hash,
                            model_name=embedding_service.model_name,
                            model_version=embedding_service.model_version,
                            dimensions=len(vector),
                            vector_data=vector.tobytes(),
                        )
                    )
            if current_index is None:
                current_index = RepositoryVectorIndex(
                    repository_id=repository_id,
                    index_version=new_index_version,
                    vector_count=len(drafts),
                    dimensions=dimension,
                    model_name=embedding_service.model_name,
                    model_version=embedding_service.model_version,
                    commit_sha=commit_sha,
                )
                session.add(current_index)
            else:
                current_index.index_version = new_index_version
                current_index.vector_count = len(drafts)
                current_index.dimensions = dimension
                current_index.model_name = embedding_service.model_name
                current_index.model_version = embedding_service.model_version
                current_index.commit_sha = commit_sha
            job = session.get(AnalysisJob, job_id)
            if job is None or job.status != "running":
                raise AppException(
                    409, "processing_job_changed", "Processing job is no longer active."
                )
            job.status = "completed"
            job.progress = 100
            job.error_message = None
            job.completed_at = utc_now()

        index_committed = True
        if old_index_version is not None:
            vector_store.remove_repository_index(repository_id, old_index_version)
    except Exception as exc:
        if vector_store is not None and new_index_version is not None and not index_committed:
            vector_store.remove_repository_index(repository_id, new_index_version)
        error_message = (
            exc.message
            if isinstance(exc, AppException)
            else "Code processing failed due to an internal error."
        )
        with session_factory() as session:
            job = session.get(AnalysisJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error_message = error_message
                job.completed_at = utc_now()
                session.commit()
        logger.error(
            "Repository code processing failed",
            extra={"error_type": type(exc).__name__},
        )


async def search_repository_chunks(
    session: Session,
    repository_id: UUID,
    query: str,
    top_k: int,
    embedding_provider: EmbeddingProvider,
    vector_store: VectorStore,
    settings: Settings,
) -> list[tuple[CodeChunk, float]]:
    index = session.get(RepositoryVectorIndex, repository_id)
    if index is None:
        raise AppException(
            409, "repository_not_processed", "Process repository source files before searching."
        )
    if index.vector_count == 0:
        return []
    if (
        embedding_provider.model_name != index.model_name
        or embedding_provider.model_version != index.model_version
    ):
        raise AppException(
            409,
            "embedding_model_changed",
            "Repository embeddings use a different model; reprocess the repository first.",
        )

    embedding_service = EmbeddingService(embedding_provider, settings.embedding_batch_size)
    query_vector = await asyncio.to_thread(embedding_service.embed_query, query, index.dimensions)
    hits = await asyncio.to_thread(
        vector_store.search_repository,
        repository_id,
        index.index_version,
        query_vector,
        expected_count=index.vector_count,
        expected_dimension=index.dimensions,
        top_k=top_k,
    )
    if not hits:
        return []
    ordinals = [hit.ordinal for hit in hits]
    chunks = session.scalars(
        select(CodeChunk).where(
            CodeChunk.repository_id == repository_id,
            CodeChunk.vector_ordinal.in_(ordinals),
        )
    )
    chunks_by_ordinal = {chunk.vector_ordinal: chunk for chunk in chunks}
    if len(chunks_by_ordinal) != len(hits):
        raise AppException(
            503, "vector_index_invalid", "Repository vector metadata is inconsistent."
        )
    return [(chunks_by_ordinal[hit.ordinal], hit.score) for hit in hits]
