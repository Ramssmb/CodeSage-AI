from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.github_service import validate_github_repository_url


class RepositoryCreateRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2_048)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        return validate_github_repository_url(value).canonical_url


class RepositoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    github_repo_id: int
    full_name: str
    url: str
    description: str | None
    default_branch: str | None
    primary_language: str | None
    stars: int
    forks: int
    github_updated_at: datetime | None
    visibility: str
    branches: list[dict[str, str]]
    recent_commits: list[dict[str, str | None]]
    created_at: datetime
    updated_at: datetime


class RepositoryPage(BaseModel):
    items: list[RepositoryRead]
    total: int
    limit: int
    offset: int


class IngestionJobRead(BaseModel):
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


class RepositoryIngestionStatus(BaseModel):
    repository_id: UUID
    status: Literal["not_started", "queued", "running", "completed", "failed", "cancelled"]
    job_id: UUID | None = None
    progress: int = 0
    error_message: str | None = None
    updated_at: datetime | None = None


class RepositoryFileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    commit_sha: str
    path: str
    blob_sha: str | None
    size_bytes: int
    language: str | None
    line_count: int | None
    content_hash: str | None


class RepositoryFilePage(BaseModel):
    items: list[RepositoryFileRead]
    total: int
    limit: int
    offset: int
