from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, get_github_client
from app.core.exceptions import AppException
from app.database.session import get_db
from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.users import Repository, RepositoryMembership, User
from app.schemas.repositories import (
    IngestionJobRead,
    RepositoryCreateRequest,
    RepositoryFilePage,
    RepositoryIngestionStatus,
    RepositoryPage,
    RepositoryRead,
)
from app.services.github_service import GitHubClient, validate_github_repository_url
from app.services.repository_ingestion_service import run_ingestion_job
from app.services.repository_service import get_authorized_repository, register_repository

router = APIRouter(prefix="/repositories", tags=["repositories"])


@router.post(
    "", response_model=RepositoryRead, status_code=201, summary="Register a GitHub repository"
)
async def create_repository(
    payload: RepositoryCreateRequest,
    response: Response,
    session: Annotated[Session, Depends(get_db)],
    github: Annotated[GitHubClient, Depends(get_github_client)],
    user: Annotated[User, Depends(get_current_user)],
) -> Repository:
    parsed_url = validate_github_repository_url(payload.url)
    repository, created = await register_repository(session, github, parsed_url, user.id)
    if not created:
        response.status_code = 200
    return repository


@router.get("", response_model=RepositoryPage, summary="List registered repositories")
def list_repositories(
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RepositoryPage:
    total = (
        session.scalar(
            select(func.count())
            .select_from(Repository)
            .join(RepositoryMembership, RepositoryMembership.repository_id == Repository.id)
            .where(
                Repository.visibility == "public",
                RepositoryMembership.user_id == user.id,
            )
        )
        or 0
    )
    items = list(
        session.scalars(
            select(Repository)
            .join(RepositoryMembership, RepositoryMembership.repository_id == Repository.id)
            .where(
                Repository.visibility == "public",
                RepositoryMembership.user_id == user.id,
            )
            .order_by(Repository.created_at.desc(), Repository.id)
            .limit(limit)
            .offset(offset)
        )
    )
    return RepositoryPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/{repository_id}", response_model=RepositoryRead, summary="Get repository metadata")
def get_repository(
    repository_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> Repository:
    return get_authorized_repository(session, repository_id, user.id)


@router.post(
    "/{repository_id}/ingest",
    response_model=IngestionJobRead,
    status_code=202,
    summary="Start safe source-file ingestion",
)
def ingest_repository(
    repository_id: UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> AnalysisJob:
    get_authorized_repository(session, repository_id, user.id)

    active_job = session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.repository_id == repository_id,
            AnalysisJob.job_type == "ingestion",
            AnalysisJob.status.in_(("queued", "running")),
        )
        .order_by(AnalysisJob.created_at.desc())
    )
    if active_job is not None:
        return active_job

    job = AnalysisJob(
        repository_id=repository_id,
        requested_by_id=user.id,
        job_type="ingestion",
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
                AnalysisJob.job_type == "ingestion",
                AnalysisJob.status.in_(("queued", "running")),
            )
            .order_by(AnalysisJob.created_at.desc())
        )
        if active_job is not None:
            return active_job
        raise AppException(
            409, "ingestion_conflict", "An ingestion job could not be started."
        ) from None
    background_tasks.add_task(
        run_ingestion_job,
        request.app.state.session_factory,
        request.app.state.github_client_factory,
        request.app.state.settings,
        repository_id,
        job.id,
    )
    return job


@router.get(
    "/{repository_id}/files",
    response_model=RepositoryFilePage,
    summary="List ingested file metadata",
)
def list_repository_files(
    repository_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RepositoryFilePage:
    get_authorized_repository(session, repository_id, user.id)
    query = select(RepositoryFile).where(RepositoryFile.repository_id == repository_id)
    total = (
        session.scalar(
            select(func.count())
            .select_from(RepositoryFile)
            .where(RepositoryFile.repository_id == repository_id)
        )
        or 0
    )
    items = list(session.scalars(query.order_by(RepositoryFile.path).limit(limit).offset(offset)))
    return RepositoryFilePage(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/{repository_id}/status",
    response_model=RepositoryIngestionStatus,
    summary="Get the latest ingestion status",
)
def get_repository_status(
    repository_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> RepositoryIngestionStatus:
    get_authorized_repository(session, repository_id, user.id)
    job = session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.repository_id == repository_id,
            AnalysisJob.job_type == "ingestion",
        )
        .order_by(AnalysisJob.created_at.desc())
    )
    if job is None:
        return RepositoryIngestionStatus(repository_id=repository_id, status="not_started")
    return RepositoryIngestionStatus(
        repository_id=repository_id,
        status=job.status,
        job_id=job.id,
        progress=job.progress,
        error_message=job.error_message,
        updated_at=job.updated_at,
    )
