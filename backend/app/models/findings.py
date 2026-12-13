from uuid import UUID

from sqlalchemy import CheckConstraint, Float, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.base import Timestamped, UUIDPrimaryKey

SEVERITY_VALUES = "'critical', 'high', 'medium', 'low', 'informational'"
FINDING_STATUS_VALUES = "'open', 'dismissed', 'resolved'"


class SecurityFinding(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "security_findings"
    __table_args__ = (
        CheckConstraint(f"severity IN ({SEVERITY_VALUES})", name="severity"),
        CheckConstraint(f"status IN ({FINDING_STATUS_VALUES})", name="status"),
        CheckConstraint("source IN ('scanner', 'ai')", name="source"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        CheckConstraint("line_number IS NULL OR line_number > 0", name="positive_line"),
    )

    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    analysis_job_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("analysis_jobs.id", ondelete="SET NULL"), index=True
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="scanner")
    rule_id: Mapped[str | None] = mapped_column(String(255))
    severity: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str | None] = mapped_column(String(1024))
    line_number: Mapped[int | None] = mapped_column(Integer)
    evidence: Mapped[str | None] = mapped_column(Text)
    remediation: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)


class BugFinding(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "bug_findings"
    __table_args__ = (
        CheckConstraint(f"severity IN ({SEVERITY_VALUES})", name="severity"),
        CheckConstraint(f"status IN ({FINDING_STATUS_VALUES})", name="status"),
        CheckConstraint("source IN ('scanner', 'ai')", name="source"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        CheckConstraint("line_number IS NULL OR line_number > 0", name="positive_line"),
    )

    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    analysis_job_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("analysis_jobs.id", ondelete="SET NULL"), index=True
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="scanner")
    rule_id: Mapped[str | None] = mapped_column(String(255))
    severity: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str | None] = mapped_column(String(1024))
    line_number: Mapped[int | None] = mapped_column(Integer)
    evidence: Mapped[str | None] = mapped_column(Text)
    remediation: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
