from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class AnalysisJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    job_type: str
    status: str
    progress: int
    error_message: str | None
    scanner_status: list[dict[str, str | int]]
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class RepositoryAnalysisStatus(BaseModel):
    repository_id: UUID
    status: Literal["not_started", "queued", "running", "completed", "failed", "cancelled"]
    job_id: UUID | None = None
    progress: int = 0
    error_message: str | None = None
    scanner_status: list[dict[str, str | int]] = []
    updated_at: datetime | None = None


class FindingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: Literal["bug", "security"]
    source: Literal["scanner", "ai"]
    rule_id: str | None
    severity: Literal["critical", "high", "medium", "low", "informational"]
    status: Literal["open", "dismissed", "resolved"]
    title: str
    description: str
    file_path: str | None
    line_number: int | None
    evidence: str | None
    remediation: str | None
    confidence: float
    created_at: datetime
    updated_at: datetime


class FindingPage(BaseModel):
    items: list[FindingRead]
    total: int
    limit: int
    offset: int
