from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ExplanationLevel = Literal["beginner", "advanced"]
ExplanationKind = Literal[
    "function",
    "class",
    "file",
    "algorithm",
    "api_endpoint",
    "data_flow",
    "dependency",
]


class ChatRequest(BaseModel):
    repository_id: UUID
    message: str = Field(min_length=1, max_length=4_000)
    session_id: UUID | None = None
    explanation_level: ExplanationLevel = "advanced"

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message must not be blank.")
        return value


class ExplainRequest(BaseModel):
    target: str = Field(min_length=1, max_length=1_024)
    kind: ExplanationKind
    level: ExplanationLevel = "beginner"

    @field_validator("target")
    @classmethod
    def validate_target(cls, value: str) -> str:
        value = value.strip()
        if not value or "\x00" in value or "\\" in value:
            raise ValueError("Target must be a non-empty repository symbol or path.")
        if value.startswith("/") or any(part == ".." for part in value.split("/")):
            raise ValueError("Target path must remain inside the repository.")
        return value


class ArchitectureRequest(BaseModel):
    level: ExplanationLevel = "advanced"


class Citation(BaseModel):
    chunk_id: UUID
    file_path: str
    start_line: int
    end_line: int
    language: str
    score: float
    snippet: str


class ChatAnswer(BaseModel):
    direct_answer: str
    explanation: str
    citations: list[Citation]
    limitations: list[str]
    evidence_status: Literal["supported", "insufficient"]
    mermaid: str | None = None


class UsageRead(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    estimated_cost_usd: float | None = None
    provider: str | None = None
    model: str | None = None


class ChatResponse(ChatAnswer):
    session_id: UUID
    message_id: UUID
    usage: UsageRead


class ChatSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    title: str | None
    created_at: datetime
    updated_at: datetime


class ChatSessionPage(BaseModel):
    items: list[ChatSessionRead]
    total: int
    limit: int
    offset: int


class ChatMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    role: Literal["user", "assistant"]
    content: str
    citations: list[dict[str, str | int | float]]
    model: str | None
    token_count: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    estimated_cost_usd: float | None
    created_at: datetime


class ChatMessagePage(BaseModel):
    items: list[ChatMessageRead]
    total: int
    limit: int
    offset: int


class ChatDeleteResponse(BaseModel):
    deleted: bool
