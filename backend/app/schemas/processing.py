from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProcessingJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    job_type: str
    status: str
    progress: int
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class RepositoryProcessingStatus(BaseModel):
    repository_id: UUID
    status: Literal["not_started", "queued", "running", "completed", "failed", "cancelled"]
    job_id: UUID | None = None
    progress: int = 0
    error_message: str | None = None
    updated_at: datetime | None = None


class CodeChunkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    commit_sha: str
    file_path: str
    language: str
    start_line: int
    end_line: int
    source_text: str
    content_hash: str


class CodeChunkPage(BaseModel):
    items: list[CodeChunkRead]
    total: int
    limit: int
    offset: int


class RepositorySearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4_000)
    top_k: int = Field(default=5, ge=1, le=50)

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Query must not be blank.")
        return value


class RepositorySearchResult(CodeChunkRead):
    score: float


class RepositorySearchResponse(BaseModel):
    items: list[RepositorySearchResult]
    total: int
    query: str
