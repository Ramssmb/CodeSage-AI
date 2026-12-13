from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.base import Timestamped, UUIDPrimaryKey


class CodeChunk(UUIDPrimaryKey, Timestamped, Base):
    __tablename__ = "code_chunks"
    __table_args__ = (
        CheckConstraint("start_line >= 1", name="positive_start_line"),
        CheckConstraint("end_line >= start_line", name="valid_line_range"),
        CheckConstraint("vector_ordinal >= 0", name="nonnegative_vector_ordinal"),
        UniqueConstraint("repository_id", "vector_ordinal", name="uq_code_chunk_vector_ordinal"),
    )

    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False, index=True)
    language: Mapped[str] = mapped_column(String(64), nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    vector_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class EmbeddingCache(Base):
    __tablename__ = "embedding_cache"

    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    content_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    model_name: Mapped[str] = mapped_column(String(255), primary_key=True)
    model_version: Mapped[str] = mapped_column(String(64), primary_key=True)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    vector_data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class RepositoryVectorIndex(Timestamped, Base):
    __tablename__ = "repository_vector_indexes"
    __table_args__ = (
        CheckConstraint("index_version >= 1", name="positive_index_version"),
        CheckConstraint("vector_count >= 0", name="nonnegative_vector_count"),
        CheckConstraint("dimensions >= 0", name="nonnegative_dimensions"),
    )

    repository_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    index_version: Mapped[int] = mapped_column(Integer, nullable=False)
    vector_count: Mapped[int] = mapped_column(Integer, nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    commit_sha: Mapped[str | None] = mapped_column(String(64))
