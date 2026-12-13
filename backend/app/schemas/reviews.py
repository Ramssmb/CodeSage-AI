from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ReviewCategory = Literal["code_quality", "performance", "security", "reliability", "best_practices"]
ReviewSeverity = Literal["critical", "high", "medium", "low", "informational"]


class CodeReviewRequest(BaseModel):
    repository_id: UUID | None = None
    file_path: str | None = Field(default=None, min_length=1, max_length=1024)
    code: str | None = Field(default=None, min_length=1, max_length=50_000)
    language: str | None = Field(default=None, min_length=1, max_length=32)
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)


class RepositorySourceRead(BaseModel):
    file_path: str
    language: str
    content: str
    content_hash: str


class ReviewFindingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    category: ReviewCategory
    severity: ReviewSeverity
    confidence: float
    file_path: str
    start_line: int
    end_line: int
    explanation: str
    evidence: str
    why_it_matters: str
    suggested_fix: str
    code_example: str | None
    source: Literal["scanner", "ai"]
    validation_status: Literal["scanner", "potential", "improvement"]
    created_at: datetime


class CodeReviewRead(BaseModel):
    id: UUID
    repository_id: UUID | None
    target_ref: str | None
    target_type: Literal["file", "section", "snippet"]
    language: str
    status: Literal["pending", "completed", "failed"]
    summary: str | None
    model: str | None
    findings: list[ReviewFindingRead]
    created_at: datetime
    updated_at: datetime


class CodeReviewPage(BaseModel):
    items: list[CodeReviewRead]
    total: int
    limit: int
    offset: int


class GenerateTestsRequest(BaseModel):
    repository_id: UUID
    file_path: str = Field(min_length=1, max_length=1024)
    symbol: str = Field(min_length=1, max_length=255, pattern=r"^[A-Za-z_]\w*$")


class GeneratedTestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    target_file: str
    target_symbol: str | None
    framework: str
    test_code: str
    explanation: str
    test_cases: list[dict[str, str]]
    uncovered_cases: list[str]
    model: str | None
    source_hash: str
    status: Literal["draft", "accepted"]
    created_at: datetime


class GeneratedTestPage(BaseModel):
    items: list[GeneratedTestRead]
    total: int
    limit: int
    offset: int


class ExecutionUnavailable(BaseModel):
    detail: str


class LLMReviewFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    category: ReviewCategory
    severity: ReviewSeverity
    confidence: float = Field(ge=0, le=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    evidence: str = Field(min_length=1, max_length=10_000)
    explanation: str = Field(min_length=1, max_length=4_000)
    why_it_matters: str = Field(min_length=1, max_length=2_000)
    suggested_fix: str = Field(min_length=1, max_length=4_000)
    code_example: str | None = Field(default=None, max_length=10_000)
    validation_status: Literal["potential", "improvement"]


class LLMReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=4_000)
    findings: list[LLMReviewFinding] = Field(max_length=100)


class LLMTestCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    purpose: str = Field(min_length=1, max_length=1_000)


class LLMTestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    test_code: str = Field(min_length=1, max_length=30_000)
    explanation: str = Field(min_length=1, max_length=4_000)
    test_cases: list[LLMTestCase] = Field(min_length=1, max_length=100)
    uncovered_cases: list[str] = Field(max_length=100)
