from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, Float, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.base import Timestamped, UUIDPrimaryKey


class ChatSession(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "chat_sessions"

    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str | None] = mapped_column(String(255))
    conversation_summary: Mapped[str | None] = mapped_column(Text)


class ChatMessage(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('system', 'user', 'assistant', 'tool')",
            name="role",
        ),
        CheckConstraint("token_count IS NULL OR token_count >= 0", name="nonnegative_tokens"),
        CheckConstraint(
            "prompt_tokens IS NULL OR prompt_tokens >= 0", name="nonnegative_prompt_tokens"
        ),
        CheckConstraint(
            "completion_tokens IS NULL OR completion_tokens >= 0",
            name="nonnegative_completion_tokens",
        ),
        CheckConstraint(
            "estimated_cost_usd IS NULL OR estimated_cost_usd >= 0",
            name="nonnegative_estimated_cost",
        ),
    )

    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[dict[str, str | int | float]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    model: Mapped[str | None] = mapped_column(String(255))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    token_count: Mapped[int | None] = mapped_column()
    prompt_tokens: Mapped[int | None] = mapped_column()
    completion_tokens: Mapped[int | None] = mapped_column()
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float)


class CodeReview(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "code_reviews"

    repository_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repositories.id", ondelete="SET NULL"), index=True
    )
    requested_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    target_ref: Mapped[str | None] = mapped_column(String(1024))
    target_type: Mapped[str] = mapped_column(String(16), nullable=False, default="snippet")
    language: Mapped[str] = mapped_column(String(32), nullable=False, default="Python")
    model: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    summary: Mapped[str | None] = mapped_column(Text)
    findings: Mapped[list[dict[str, str]]] = mapped_column(JSON, nullable=False, default=list)

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'completed', 'failed')", name="status"),
        CheckConstraint("target_type IN ('file', 'section', 'snippet')", name="target_type"),
    )


class GeneratedTest(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "generated_tests"
    __table_args__ = (CheckConstraint("status IN ('draft', 'accepted')", name="status"),)

    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    requested_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    target_file: Mapped[str] = mapped_column(String(1024), nullable=False)
    target_symbol: Mapped[str | None] = mapped_column(String(255))
    framework: Mapped[str] = mapped_column(String(64), nullable=False, default="pytest")
    test_code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    test_cases: Mapped[list[dict[str, str]]] = mapped_column(JSON, nullable=False, default=list)
    uncovered_cases: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    model: Mapped[str | None] = mapped_column(String(255))
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")


class ReviewFinding(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "review_findings"
    __table_args__ = (
        CheckConstraint(
            "category IN ('code_quality', 'performance', 'security', 'reliability', "
            "'best_practices')",
            name="category",
        ),
        CheckConstraint(
            "severity IN ('critical', 'high', 'medium', 'low', 'informational')",
            name="severity",
        ),
        CheckConstraint("source IN ('scanner', 'ai')", name="source"),
        CheckConstraint(
            "validation_status IN ('scanner', 'potential', 'improvement')",
            name="validation_status",
        ),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint("start_line >= 1 AND end_line >= start_line", name="line_range"),
        Index("ix_review_findings_review_severity", "review_id", "severity"),
    )

    review_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("code_reviews.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    start_line: Mapped[int] = mapped_column(nullable=False)
    end_line: Mapped[int] = mapped_column(nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    why_it_matters: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_fix: Mapped[str] = mapped_column(Text, nullable=False)
    code_example: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    validation_status: Mapped[str] = mapped_column(String(16), nullable=False)
