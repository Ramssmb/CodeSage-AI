"""Add repository access memberships and revocable auth state.

Revision ID: a9f6b1240c73
Revises: 48e21d08c5af
Create Date: 2025-02-01 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "a9f6b1240c73"
down_revision: str | None = "7d2c4a91f0b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE_INGESTION = "job_type = 'ingestion' AND status IN ('queued', 'running')"


def upgrade() -> None:
    connection = op.get_bind()
    duplicate = connection.execute(
        text(
            "SELECT repository_id FROM analysis_jobs "
            f"WHERE {ACTIVE_INGESTION} GROUP BY repository_id HAVING COUNT(*) > 1 LIMIT 1"
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "Resolve duplicate queued/running ingestion jobs before applying Phase 9 migration."
        )

    op.create_table(
        "repository_memberships",
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("repository_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "repository_id"),
    )
    op.create_index(
        "ix_repository_memberships_repository_id",
        "repository_memberships",
        ["repository_id"],
        unique=False,
    )
    op.execute(
        text(
            "INSERT INTO repository_memberships (user_id, repository_id) "
            "SELECT owner_id, id FROM repositories WHERE owner_id IS NOT NULL"
        )
    )

    op.create_table(
        "auth_rate_limits",
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("attempts > 0", name="ck_auth_rate_limits_attempts_positive"),
        sa.PrimaryKeyConstraint("key_hash"),
    )
    op.create_index(
        "ix_auth_rate_limits_window_started_at",
        "auth_rate_limits",
        ["window_started_at"],
        unique=False,
    )

    op.create_table(
        "revoked_tokens",
        sa.Column("jti", sa.String(length=36), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("jti"),
    )
    op.create_index("ix_revoked_tokens_expires_at", "revoked_tokens", ["expires_at"], unique=False)

    op.create_index(
        "uq_analysis_jobs_active_ingestion",
        "analysis_jobs",
        ["repository_id"],
        unique=True,
        sqlite_where=text(ACTIVE_INGESTION),
        postgresql_where=text(ACTIVE_INGESTION),
    )


def downgrade() -> None:
    op.drop_index("uq_analysis_jobs_active_ingestion", table_name="analysis_jobs")
    op.drop_index("ix_revoked_tokens_expires_at", table_name="revoked_tokens")
    op.drop_table("revoked_tokens")
    op.drop_index("ix_auth_rate_limits_window_started_at", table_name="auth_rate_limits")
    op.drop_table("auth_rate_limits")
    op.drop_index(
        "ix_repository_memberships_repository_id",
        table_name="repository_memberships",
    )
    op.drop_table("repository_memberships")
