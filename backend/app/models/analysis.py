from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.base import Timestamped, UUIDPrimaryKey


class AnalysisJob(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "analysis_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="status",
        ),
        CheckConstraint("job_type IN ('analysis', 'ingestion', 'processing')", name="job_type"),
        CheckConstraint("progress BETWEEN 0 AND 100", name="progress_range"),
        Index(
            "uq_analysis_jobs_active_processing",
            "repository_id",
            unique=True,
            sqlite_where=text("job_type = 'processing' AND status IN ('queued', 'running')"),
            postgresql_where=text("job_type = 'processing' AND status IN ('queued', 'running')"),
        ),
        Index(
            "uq_analysis_jobs_active_analysis",
            "repository_id",
            unique=True,
            sqlite_where=text("job_type = 'analysis' AND status IN ('queued', 'running')"),
            postgresql_where=text("job_type = 'analysis' AND status IN ('queued', 'running')"),
        ),
        Index(
            "uq_analysis_jobs_active_ingestion",
            "repository_id",
            unique=True,
            sqlite_where=text("job_type = 'ingestion' AND status IN ('queued', 'running')"),
            postgresql_where=text("job_type = 'ingestion' AND status IN ('queued', 'running')"),
        ),
    )

    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    requested_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    job_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="analysis", server_default="analysis", index=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="queued", server_default="queued", index=True
    )
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scanner_status: Mapped[list[dict[str, str | int]]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )


class RepositoryFile(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "repository_files"
    __table_args__ = (
        CheckConstraint("size_bytes >= 0", name="nonnegative_size"),
        CheckConstraint("line_count IS NULL OR line_count >= 0", name="nonnegative_lines"),
        UniqueConstraint("repository_id", "commit_sha", "path", name="uq_repository_file_revision"),
    )

    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    blob_sha: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    language: Mapped[str | None] = mapped_column(String(100))
    line_count: Mapped[int | None] = mapped_column(Integer)
    content_hash: Mapped[str | None] = mapped_column(String(128))
