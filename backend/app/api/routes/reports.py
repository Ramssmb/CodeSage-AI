import json
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.exceptions import AppException
from app.database.session import get_db
from app.models.reports import AnalysisReport
from app.models.users import Repository, RepositoryMembership, User
from app.schemas.reports import (
    AnalysisReportPage,
    AnalysisReportRead,
    AnalysisReportSummary,
    ReportCreateRequest,
)
from app.services.report_service import (
    build_report_content,
    render_pdf_report,
    safe_report_filename,
)
from app.services.repository_service import get_authorized_repository

router = APIRouter(prefix="/reports", tags=["reports"])


def _owned_report(session: Session, report_id: UUID, user_id: UUID) -> AnalysisReport:
    report = session.scalar(
        select(AnalysisReport)
        .join(Repository, Repository.id == AnalysisReport.repository_id)
        .join(RepositoryMembership, RepositoryMembership.repository_id == Repository.id)
        .where(
            AnalysisReport.id == report_id,
            AnalysisReport.requested_by_id == user_id,
            RepositoryMembership.user_id == user_id,
        )
    )
    if report is None:
        raise AppException(404, "report_not_found", "Report was not found.")
    return report


@router.post("", response_model=AnalysisReportSummary, status_code=201)
def create_report(
    payload: ReportCreateRequest,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> AnalysisReportSummary:
    repository = get_authorized_repository(session, payload.repository_id, user.id)
    content = build_report_content(session, repository, user.id, request.app.state.settings)
    report = AnalysisReport(
        repository_id=repository.id,
        requested_by_id=user.id,
        format=payload.format,
        status="ready",
        content=content,
        generated_at=datetime.now(UTC),
    )
    session.add(report)
    session.commit()
    session.refresh(report)
    return AnalysisReportSummary.model_validate(report, from_attributes=True)


@router.get("", response_model=AnalysisReportPage)
def list_reports(
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AnalysisReportPage:
    query = (
        select(AnalysisReport)
        .join(
            RepositoryMembership, RepositoryMembership.repository_id == AnalysisReport.repository_id
        )
        .where(
            AnalysisReport.requested_by_id == user.id,
            RepositoryMembership.user_id == user.id,
        )
    )
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = list(
        session.scalars(
            query.order_by(AnalysisReport.generated_at.desc(), AnalysisReport.id)
            .limit(limit)
            .offset(offset)
        )
    )
    return AnalysisReportPage(
        items=[AnalysisReportSummary.model_validate(item, from_attributes=True) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{report_id}", response_model=AnalysisReportRead)
def get_report(
    report_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> AnalysisReportRead:
    report = _owned_report(session, report_id, user.id)
    return AnalysisReportRead.model_validate(report, from_attributes=True)


@router.get("/{report_id}/download")
def download_report(
    report_id: UUID,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> Response:
    report = _owned_report(session, report_id, user.id)
    if report.status != "ready" or report.content is None:
        raise AppException(409, "report_not_ready", "The report is not ready to download.")
    repository = session.get(Repository, report.repository_id)
    if repository is None:
        raise AppException(404, "report_not_found", "Report was not found.")
    if report.format == "pdf":
        body = render_pdf_report(report.content, request.app.state.settings.report_max_bytes)
        media_type = "application/pdf"
        extension = "pdf"
    else:
        body = json.dumps(report.content, ensure_ascii=False, indent=2).encode("utf-8")
        if len(body) > request.app.state.settings.report_max_bytes:
            raise AppException(
                413, "report_too_large", "The generated JSON exceeds the configured size limit."
            )
        media_type = "application/json"
        extension = "json"
    filename = safe_report_filename(repository.full_name, report.id, extension)
    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
