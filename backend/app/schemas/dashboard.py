from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class DashboardJob(BaseModel):
    id: UUID
    repository_id: UUID
    repository_name: str
    job_type: Literal["ingestion", "processing", "analysis"]
    status: str
    progress: int
    created_at: datetime
    updated_at: datetime


class DashboardReview(BaseModel):
    id: UUID
    repository_id: UUID | None
    repository_name: str | None
    target_ref: str | None
    status: str
    created_at: datetime


class DashboardSummary(BaseModel):
    total_repositories: int
    analyzed_repositories: int
    security_findings: int
    security_by_severity: dict[str, int]
    high_critical_security_findings: int
    bug_findings: int
    bug_by_severity: dict[str, int]
    language_distribution: list[dict[str, str | int]]
    recent_jobs: list[DashboardJob]
    recent_reviews: list[DashboardReview]


class ApplicationSettingsRead(BaseModel):
    llm_provider: Literal["none", "openai", "ollama"]
    llm_configured: bool
    llm_model: str | None
    reports_available: bool
    test_execution_available: bool
