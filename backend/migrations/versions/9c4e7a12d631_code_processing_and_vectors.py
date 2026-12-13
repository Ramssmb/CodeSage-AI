"""code chunks, embedding cache, and vector index metadata

Revision ID: 9c4e7a12d631
Revises: f3b5fd23b021
Create Date: 2026-12-13 14:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9c4e7a12d631"
down_revision: str | None = "f3b5fd23b021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("analysis_jobs") as batch_op:
        batch_op.drop_constraint(op.f("ck_analysis_jobs_job_type"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_analysis_jobs_job_type"),
            "job_type IN ('analysis', 'ingestion', 'processing')",
        )
    op.create_index(
        "uq_analysis_jobs_active_processing",
        "analysis_jobs",
        ["repository_id"],
        unique=True,
        sqlite_where=sa.text("job_type = 'processing' AND status IN ('queued', 'running')"),
        postgresql_where=sa.text("job_type = 'processing' AND status IN ('queued', 'running')"),
    )

    op.create_table(
        "code_chunks",
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=False),
        sa.Column("file_path", sa.String(length=1024), nullable=False),
        sa.Column("language", sa.String(length=64), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("vector_ordinal", sa.Integer(), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("start_line >= 1", name=op.f("ck_code_chunks_positive_start_line")),
        sa.CheckConstraint("end_line >= start_line", name=op.f("ck_code_chunks_valid_line_range")),
        sa.CheckConstraint(
            "vector_ordinal >= 0", name=op.f("ck_code_chunks_nonnegative_vector_ordinal")
        ),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_code_chunks")),
        sa.UniqueConstraint(
            "repository_id", "vector_ordinal", name=op.f("uq_code_chunk_vector_ordinal")
        ),
    )
    op.create_index(op.f("ix_code_chunks_repository_id"), "code_chunks", ["repository_id"])
    op.create_index(op.f("ix_code_chunks_file_path"), "code_chunks", ["file_path"])
    op.create_index(op.f("ix_code_chunks_content_hash"), "code_chunks", ["content_hash"])

    op.create_table(
        "embedding_cache",
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=255), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("vector_data", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint(
            "repository_id",
            "content_hash",
            "model_name",
            "model_version",
            name=op.f("pk_embedding_cache"),
        ),
    )

    op.create_table(
        "repository_vector_indexes",
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("index_version", sa.Integer(), nullable=False),
        sa.Column("vector_count", sa.Integer(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("model_name", sa.String(length=255), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "index_version >= 1", name=op.f("ck_repository_vector_indexes_positive_index_version")
        ),
        sa.CheckConstraint(
            "vector_count >= 0", name=op.f("ck_repository_vector_indexes_nonnegative_vector_count")
        ),
        sa.CheckConstraint(
            "dimensions >= 0", name=op.f("ck_repository_vector_indexes_nonnegative_dimensions")
        ),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("repository_id", name=op.f("pk_repository_vector_indexes")),
    )


def downgrade() -> None:
    op.drop_table("repository_vector_indexes")
    op.drop_table("embedding_cache")
    op.drop_index("uq_analysis_jobs_active_processing", table_name="analysis_jobs")
    op.drop_index(op.f("ix_code_chunks_content_hash"), table_name="code_chunks")
    op.drop_index(op.f("ix_code_chunks_file_path"), table_name="code_chunks")
    op.drop_index(op.f("ix_code_chunks_repository_id"), table_name="code_chunks")
    op.drop_table("code_chunks")

    with op.batch_alter_table("analysis_jobs") as batch_op:
        batch_op.drop_constraint(op.f("ck_analysis_jobs_job_type"), type_="check")
        batch_op.create_check_constraint(
            op.f("ck_analysis_jobs_job_type"),
            "job_type IN ('analysis', 'ingestion')",
        )
