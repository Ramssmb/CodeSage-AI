"""add owner-scoped code reviews, findings, and generated-test metadata

Revision ID: 7d2c4a91f0b3
Revises: 6f3a2d1b8c40
Create Date: 2026-12-14 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7d2c4a91f0b3"
down_revision: str | None = "6f3a2d1b8c40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("code_reviews") as batch:
        batch.add_column(
            sa.Column("target_type", sa.String(length=16), nullable=False, server_default="snippet")
        )
        batch.add_column(
            sa.Column("language", sa.String(length=32), nullable=False, server_default="Python")
        )
        batch.add_column(sa.Column("model", sa.String(length=255), nullable=True))
        batch.create_check_constraint(
            "ck_code_reviews_target_type",
            "target_type IN ('file', 'section', 'snippet')",
        )

    op.add_column(
        "generated_tests",
        sa.Column("explanation", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "generated_tests",
        sa.Column("test_cases", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "generated_tests",
        sa.Column("uncovered_cases", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column("generated_tests", sa.Column("model", sa.String(length=255), nullable=True))
    op.add_column(
        "generated_tests",
        sa.Column("source_hash", sa.String(length=64), nullable=False, server_default=""),
    )

    op.create_table(
        "review_findings",
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("file_path", sa.String(length=1024), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("why_it_matters", sa.Text(), nullable=False),
        sa.Column("suggested_fix", sa.Text(), nullable=False),
        sa.Column("code_example", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("validation_status", sa.String(length=16), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "category IN ('code_quality', 'performance', 'security', 'reliability', "
            "'best_practices')",
            name="ck_review_findings_category",
        ),
        sa.CheckConstraint(
            "severity IN ('critical', 'high', 'medium', 'low', 'informational')",
            name="ck_review_findings_severity",
        ),
        sa.CheckConstraint("source IN ('scanner', 'ai')", name="ck_review_findings_source"),
        sa.CheckConstraint(
            "validation_status IN ('scanner', 'potential', 'improvement')",
            name="ck_review_findings_validation_status",
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_review_findings_confidence_range",
        ),
        sa.CheckConstraint(
            "start_line >= 1 AND end_line >= start_line",
            name="ck_review_findings_line_range",
        ),
        sa.ForeignKeyConstraint(["review_id"], ["code_reviews.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_review_findings_review_id", "review_findings", ["review_id"])
    op.create_index(
        "ix_review_findings_review_severity",
        "review_findings",
        ["review_id", "severity"],
    )


def downgrade() -> None:
    op.drop_index("ix_review_findings_review_severity", table_name="review_findings")
    op.drop_index("ix_review_findings_review_id", table_name="review_findings")
    op.drop_table("review_findings")

    op.drop_column("generated_tests", "source_hash")
    op.drop_column("generated_tests", "model")
    op.drop_column("generated_tests", "uncovered_cases")
    op.drop_column("generated_tests", "test_cases")
    op.drop_column("generated_tests", "explanation")

    with op.batch_alter_table("code_reviews") as batch:
        batch.drop_constraint("ck_code_reviews_target_type", type_="check")
        batch.drop_column("model")
        batch.drop_column("language")
        batch.drop_column("target_type")
