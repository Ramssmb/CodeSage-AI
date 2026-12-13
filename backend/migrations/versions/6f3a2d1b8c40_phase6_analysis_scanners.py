"""add analysis job scanner status and active analysis index

Revision ID: 6f3a2d1b8c40
Revises: 48e21d08c5af
Create Date: 2026-12-13 17:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6f3a2d1b8c40"
down_revision: str | None = "48e21d08c5af"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "analysis_jobs",
        sa.Column(
            "scanner_status",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    op.create_index(
        "uq_analysis_jobs_active_analysis",
        "analysis_jobs",
        ["repository_id"],
        unique=True,
        sqlite_where=sa.text("job_type = 'analysis' AND status IN ('queued', 'running')"),
        postgresql_where=sa.text("job_type = 'analysis' AND status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_index("uq_analysis_jobs_active_analysis", table_name="analysis_jobs")
    op.drop_column("analysis_jobs", "scanner_status")
