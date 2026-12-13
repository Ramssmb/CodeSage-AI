from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import and_, distinct, func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.database.session import get_db
from app.models.analysis import AnalysisJob, RepositoryFile
from app.models.findings import BugFinding, SecurityFinding
from app.models.users import Repository, RepositoryMembership, User
from app.models.workflows import CodeReview
from app.schemas.dashboard import (
    ApplicationSettingsRead,
    DashboardJob,
    DashboardReview,
    DashboardSummary,
)

router = APIRouter(tags=["dashboard"])
SEVERITIES = ("critical", "high", "medium", "low", "informational")


def _finding_counts(session: Session, model: type, user_id) -> dict[str, int]:
    rows = session.execute(
        select(model.severity, func.count(model.id))
        .join(Repository, Repository.id == model.repository_id)
        .join(RepositoryMembership, RepositoryMembership.repository_id == Repository.id)
        .where(
            Repository.visibility == "public",
            RepositoryMembership.user_id == user_id,
            model.status == "open",
        )
        .group_by(model.severity)
    )
    counts = dict(rows.all())
    return {severity: int(counts.get(severity, 0)) for severity in SEVERITIES}


@router.get("/dashboard/summary", response_model=DashboardSummary)
def dashboard_summary(
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> DashboardSummary:
    total_repositories = (
        session.scalar(
            select(func.count(Repository.id))
            .join(RepositoryMembership, RepositoryMembership.repository_id == Repository.id)
            .where(
                Repository.visibility == "public",
                RepositoryMembership.user_id == user.id,
            )
        )
        or 0
    )
    analyzed_repositories = (
        session.scalar(
            select(func.count(distinct(AnalysisJob.repository_id)))
            .join(Repository, Repository.id == AnalysisJob.repository_id)
            .join(RepositoryMembership, RepositoryMembership.repository_id == Repository.id)
            .where(
                Repository.visibility == "public",
                RepositoryMembership.user_id == user.id,
                AnalysisJob.job_type == "analysis",
                AnalysisJob.status == "completed",
            )
        )
        or 0
    )
    security_by_severity = _finding_counts(session, SecurityFinding, user.id)
    bug_by_severity = _finding_counts(session, BugFinding, user.id)
    security_findings = sum(security_by_severity.values())
    bug_findings = sum(bug_by_severity.values())

    languages = session.execute(
        select(RepositoryFile.language, func.count(RepositoryFile.id))
        .join(Repository, Repository.id == RepositoryFile.repository_id)
        .join(RepositoryMembership, RepositoryMembership.repository_id == Repository.id)
        .where(
            Repository.visibility == "public",
            RepositoryMembership.user_id == user.id,
            RepositoryFile.language.is_not(None),
        )
        .group_by(RepositoryFile.language)
        .order_by(func.count(RepositoryFile.id).desc(), RepositoryFile.language)
        .limit(10)
    )
    language_distribution = [
        {"language": language, "count": int(count)} for language, count in languages
    ]

    recent_job_rows = session.execute(
        select(AnalysisJob, Repository.full_name)
        .join(Repository, Repository.id == AnalysisJob.repository_id)
        .join(RepositoryMembership, RepositoryMembership.repository_id == Repository.id)
        .where(
            Repository.visibility == "public",
            RepositoryMembership.user_id == user.id,
        )
        .order_by(AnalysisJob.created_at.desc(), AnalysisJob.id)
        .limit(10)
    )
    recent_jobs = [
        DashboardJob(
            id=job.id,
            repository_id=job.repository_id,
            repository_name=repository_name,
            job_type=job.job_type,
            status=job.status,
            progress=job.progress,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )
        for job, repository_name in recent_job_rows
    ]

    review_membership_join = and_(
        RepositoryMembership.repository_id == CodeReview.repository_id,
        RepositoryMembership.user_id == user.id,
    )
    recent_review_rows = session.execute(
        select(CodeReview, Repository.full_name)
        .outerjoin(Repository, Repository.id == CodeReview.repository_id)
        .outerjoin(RepositoryMembership, review_membership_join)
        .where(
            CodeReview.requested_by_id == user.id,
            or_(CodeReview.repository_id.is_(None), RepositoryMembership.user_id.is_not(None)),
        )
        .order_by(CodeReview.created_at.desc(), CodeReview.id)
        .limit(5)
    )
    recent_reviews = [
        DashboardReview(
            id=review.id,
            repository_id=review.repository_id,
            repository_name=repository_name,
            target_ref=review.target_ref,
            status=review.status,
            created_at=review.created_at,
        )
        for review, repository_name in recent_review_rows
    ]

    return DashboardSummary(
        total_repositories=int(total_repositories),
        analyzed_repositories=int(analyzed_repositories),
        security_findings=security_findings,
        security_by_severity=security_by_severity,
        high_critical_security_findings=(
            security_by_severity["critical"] + security_by_severity["high"]
        ),
        bug_findings=bug_findings,
        bug_by_severity=bug_by_severity,
        language_distribution=language_distribution,
        recent_jobs=recent_jobs,
        recent_reviews=recent_reviews,
    )


@router.get("/settings", response_model=ApplicationSettingsRead)
def application_settings(
    request: Request,
    _user: Annotated[User, Depends(get_current_user)],
) -> ApplicationSettingsRead:
    settings = request.app.state.settings
    return ApplicationSettingsRead(
        llm_provider=settings.llm_provider,
        llm_configured=settings.llm_provider != "none",
        llm_model=settings.llm_model if settings.llm_provider != "none" else None,
        reports_available=True,
        test_execution_available=False,
    )
