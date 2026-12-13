from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ReportCreateRequest(BaseModel):
    repository_id: UUID
    format: Literal["json", "pdf"]


class AnalysisReportSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    format: Literal["json", "pdf"]
    status: Literal["pending", "ready", "failed"]
    generated_at: datetime | None


class AnalysisReportRead(AnalysisReportSummary):
    content: dict | None


class AnalysisReportPage(BaseModel):
    items: list[AnalysisReportSummary]
    total: int
    limit: int
    offset: int
