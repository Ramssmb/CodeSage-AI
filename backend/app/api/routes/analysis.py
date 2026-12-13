from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.exceptions import AppException
from app.database.session import get_db
from app.models.analysis import AnalysisJob
from app.models.findings import BugFinding, SecurityFinding
from app.models.users import User
from app.schemas.analysis import (
    AnalysisJobRead,
    FindingPage,
    FindingRead,
    RepositoryAnalysisStatus,
)
from app.services.analysis_service import run_analysis_job
from app.services.repository_service import get_authorized_repository

router = APIRouter(prefix="/repositories", tags=["analysis"])


@router.post(
    "/{repository_id}/analyze",
    response_model=AnalysisJobRead,
    status_code=202,
    summary="Run static and security analysis",
)
def analyze_repository(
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
            409,
            "repository_not_ingested",
            "Complete repository ingestion before static analysis.",
        )

    active_job = session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.repository_id == repository_id,
            AnalysisJob.job_type == "analysis",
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
        job_type="analysis",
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
                AnalysisJob.job_type == "analysis",
                AnalysisJob.status.in_(("queued", "running")),
            )
            .order_by(AnalysisJob.created_at.desc())
            .limit(1)
        )
        if active_job is not None:
            return active_job
        raise AppException(
            409, "analysis_conflict", "An analysis job could not be started."
        ) from None
    background_tasks.add_task(
        run_analysis_job,
        request.app.state.session_factory,
        request.app.state.github_client_factory,
        request.app.state.scanner_pipeline_factory,
        request.app.state.settings,
        repository_id,
        job.id,
    )
    return job


@router.get(
    "/{repository_id}/analysis-status",
    response_model=RepositoryAnalysisStatus,
    summary="Get the latest static-analysis status",
)
def get_analysis_status(
    repository_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> RepositoryAnalysisStatus:
    get_authorized_repository(session, repository_id, user.id)
    job = session.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.repository_id == repository_id,
            AnalysisJob.job_type == "analysis",
        )
        .order_by(AnalysisJob.created_at.desc())
        .limit(1)
    )
    if job is None:
        return RepositoryAnalysisStatus(
            repository_id=repository_id,
            status="not_started",
        )
    return RepositoryAnalysisStatus(
        repository_id=repository_id,
        status=job.status,
        job_id=job.id,
        progress=job.progress,
        error_message=job.error_message,
        scanner_status=job.scanner_status,
        updated_at=job.updated_at,
    )


def _finding_read(finding, kind: Literal["bug", "security"]) -> FindingRead:
    return FindingRead(
        id=finding.id,
        kind=kind,
        source=finding.source,
        rule_id=finding.rule_id,
        severity=finding.severity,
        status=finding.status,
        title=finding.title,
        description=finding.description,
        file_path=finding.file_path,
        line_number=finding.line_number,
        evidence=finding.evidence,
        remediation=finding.remediation,
        confidence=finding.confidence,
        created_at=finding.created_at,
        updated_at=finding.updated_at,
    )


@router.get(
    "/{repository_id}/findings",
    response_model=FindingPage,
    summary="List normalized bug and security findings",
)
def list_findings(
    repository_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    kind: Annotated[Literal["all", "bug", "security"], Query()] = "all",
    severity: Annotated[
        Literal["critical", "high", "medium", "low", "informational"] | None,
        Query(),
    ] = None,
    status: Annotated[Literal["open", "dismissed", "resolved"] | None, Query()] = None,
    source: Annotated[Literal["scanner", "ai"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FindingPage:
    get_authorized_repository(session, repository_id, user.id)
    rows: list[FindingRead] = []

    if kind in {"all", "security"}:
        query = select(SecurityFinding).where(SecurityFinding.repository_id == repository_id)
        if severity is not None:
            query = query.where(SecurityFinding.severity == severity)
        if status is not None:
            query = query.where(SecurityFinding.status == status)
        if source is not None:
            query = query.where(SecurityFinding.source == source)
        security_rows = list(session.scalars(query))
        rows.extend(_finding_read(item, "security") for item in security_rows)

    if kind in {"all", "bug"}:
        query = select(BugFinding).where(BugFinding.repository_id == repository_id)
        if severity is not None:
            query = query.where(BugFinding.severity == severity)
        if status is not None:
            query = query.where(BugFinding.status == status)
        if source is not None:
            query = query.where(BugFinding.source == source)
        bug_rows = list(session.scalars(query))
        rows.extend(_finding_read(item, "bug") for item in bug_rows)

    rows.sort(
        key=lambda item: (
            {"informational": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}[item.severity],
            item.created_at,
        ),
        reverse=True,
    )
    total = len(rows)
    return FindingPage(items=rows[offset : offset + limit], total=total, limit=limit, offset=offset)


@router.get(
    "/{repository_id}/security-findings",
    response_model=FindingPage,
    summary="List security findings",
)
def list_security_findings(
    repository_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    severity: Annotated[
        Literal["critical", "high", "medium", "low", "informational"] | None,
        Query(),
    ] = None,
    status: Annotated[Literal["open", "dismissed", "resolved"] | None, Query()] = None,
    source: Annotated[Literal["scanner", "ai"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FindingPage:
    return list_findings(
        repository_id,
        session,
        user,
        kind="security",
        severity=severity,
        status=status,
        source=source,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{repository_id}/bug-findings",
    response_model=FindingPage,
    summary="List bug and quality findings",
)
def list_bug_findings(
    repository_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    severity: Annotated[
        Literal["critical", "high", "medium", "low", "informational"] | None,
        Query(),
    ] = None,
    status: Annotated[Literal["open", "dismissed", "resolved"] | None, Query()] = None,
    source: Annotated[Literal["scanner", "ai"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FindingPage:
    return list_findings(
        repository_id,
        session,
        user,
        kind="bug",
        severity=severity,
        status=status,
        source=source,
        limit=limit,
        offset=offset,
    )
