from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.exceptions import AppException
from app.database.session import get_db
from app.models.analysis import AnalysisJob
from app.models.processing import CodeChunk, RepositoryVectorIndex
from app.models.users import User
from app.schemas.processing import (
    CodeChunkPage,
    CodeChunkRead,
    ProcessingJobRead,
    RepositoryProcessingStatus,
    RepositorySearchRequest,
    RepositorySearchResponse,
    RepositorySearchResult,
)
from app.services.embedding_service import EmbeddingProvider
from app.services.repository_processing_service import (
    run_processing_job,
    search_repository_chunks,
)
from app.services.repository_service import get_authorized_repository

router = APIRouter(prefix="/repositories", tags=["processing"])


@router.post(
    "/{repository_id}/process",
    response_model=ProcessingJobRead,
    status_code=202,
    summary="Build code chunks and a repository vector index",
)
def process_repository(
    repository_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> AnalysisJob:
    get_authorized_repository(session, repository_id, user.id)
    latest_ingestion = session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.repository_id == repository_id,
            AnalysisJob.job_type == "ingestion",
        )
        .order_by(AnalysisJob.created_at.desc())
        .limit(1)
    )
    if latest_ingestion is None or latest_ingestion.status != "completed":
        raise AppException(
            409, "repository_not_ingested", "Complete repository ingestion before processing."
        )

    active_job = session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.repository_id == repository_id,
            AnalysisJob.job_type == "processing",
            AnalysisJob.status.in_(("queued", "running")),
        )
        .order_by(AnalysisJob.created_at.desc())
        .limit(1)
    )
    if active_job is not None:
        return active_job

    job = AnalysisJob(
        repository_id=repository_id,
        requested_by_id=user.id,
        job_type="processing",
        status="queued",
    )
    session.add(job)
    try:
        session.commit()
        session.refresh(job)
    except IntegrityError:
        session.rollback()
        active_job = session.scalar(
            select(AnalysisJob)
            .where(
                AnalysisJob.repository_id == repository_id,
                AnalysisJob.job_type == "processing",
                AnalysisJob.status.in_(("queued", "running")),
            )
            .order_by(AnalysisJob.created_at.desc())
            .limit(1)
        )
        if active_job is not None:
            return active_job
        raise AppException(
            409, "processing_conflict", "A processing job could not be started."
        ) from None
    background_tasks.add_task(
        run_processing_job,
        request.app.state.session_factory,
        request.app.state.github_client_factory,
        request.app.state.embedding_provider_factory,
        request.app.state.vector_store_factory,
        request.app.state.settings,
        repository_id,
        job.id,
    )
    return job


@router.get(
    "/{repository_id}/processing-status",
    response_model=RepositoryProcessingStatus,
    summary="Get code processing status",
)
def get_processing_status(
    repository_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> RepositoryProcessingStatus:
    get_authorized_repository(session, repository_id, user.id)
    job = session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.repository_id == repository_id,
            AnalysisJob.job_type == "processing",
        )
        .order_by(AnalysisJob.created_at.desc())
        .limit(1)
    )
    if job is None:
        return RepositoryProcessingStatus(repository_id=repository_id, status="not_started")
    return RepositoryProcessingStatus(
        repository_id=repository_id,
        status=job.status,
        job_id=job.id,
        progress=job.progress,
        error_message=job.error_message,
        updated_at=job.updated_at,
    )


@router.get(
    "/{repository_id}/chunks",
    response_model=CodeChunkPage,
    summary="List repository code chunks",
)
def list_repository_chunks(
    repository_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CodeChunkPage:
    get_authorized_repository(session, repository_id, user.id)
    if session.get(RepositoryVectorIndex, repository_id) is None:
        raise AppException(
            409, "repository_not_processed", "Process repository source files first."
        )
    total = (
        session.scalar(
            select(func.count())
            .select_from(CodeChunk)
            .where(CodeChunk.repository_id == repository_id)
        )
        or 0
    )
    items = list(
        session.scalars(
            select(CodeChunk)
            .where(CodeChunk.repository_id == repository_id)
            .order_by(CodeChunk.vector_ordinal)
            .limit(limit)
            .offset(offset)
        )
    )
    return CodeChunkPage(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/{repository_id}/search",
    response_model=RepositorySearchResponse,
    summary="Find relevant code chunks",
)
async def search_repository(
    repository_id: UUID,
    payload: RepositorySearchRequest,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> RepositorySearchResponse:
    get_authorized_repository(session, repository_id, user.id)
    provider: EmbeddingProvider = request.app.state.embedding_provider_factory()
    results = await search_repository_chunks(
        session,
        repository_id,
        payload.query,
        payload.top_k,
        provider,
        request.app.state.vector_store_factory(),
        request.app.state.settings,
    )
    items = []
    for chunk, score in results:
        chunk_data = CodeChunkRead.model_validate(chunk, from_attributes=True).model_dump()
        items.append(RepositorySearchResult(**chunk_data, score=score))
    return RepositorySearchResponse(items=items, total=len(results), query=payload.query)
