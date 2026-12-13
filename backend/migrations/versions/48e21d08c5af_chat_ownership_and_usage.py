"""require chat ownership and record LLM usage

Revision ID: 48e21d08c5af
Revises: 9c4e7a12d631
Create Date: 2026-12-13 14:31:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "48e21d08c5af"
down_revision: str | None = "9c4e7a12d631"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    unowned_sessions = op.get_bind().scalar(
        sa.text("SELECT COUNT(*) FROM chat_sessions WHERE user_id IS NULL")
    )
    if unowned_sessions:
        raise RuntimeError(
            "Chat ownership migration found sessions without a user; assign or remove them first."
        )

    op.add_column(
        "chat_sessions",
        sa.Column("conversation_summary", sa.Text(), nullable=True),
    )
    with op.batch_alter_table("chat_sessions") as batch_op:
        batch_op.drop_constraint("fk_chat_sessions_user_id_users", type_="foreignkey")
        batch_op.alter_column(
            "user_id",
            existing_type=sa.Uuid(),
            nullable=False,
        )
        batch_op.create_foreign_key(
            "fk_chat_sessions_user_id_users",
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )

    op.add_column("chat_messages", sa.Column("prompt_tokens", sa.Integer(), nullable=True))
    op.add_column("chat_messages", sa.Column("completion_tokens", sa.Integer(), nullable=True))
    op.add_column(
        "chat_messages",
        sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
    )
    with op.batch_alter_table("chat_messages") as batch_op:
        batch_op.create_check_constraint(
            "ck_chat_messages_nonnegative_prompt_tokens",
            "prompt_tokens IS NULL OR prompt_tokens >= 0",
        )
        batch_op.create_check_constraint(
            "ck_chat_messages_nonnegative_completion_tokens",
            "completion_tokens IS NULL OR completion_tokens >= 0",
        )
        batch_op.create_check_constraint(
            "ck_chat_messages_nonnegative_estimated_cost",
            "estimated_cost_usd IS NULL OR estimated_cost_usd >= 0",
        )


def downgrade() -> None:
    with op.batch_alter_table("chat_messages") as batch_op:
        batch_op.drop_constraint("ck_chat_messages_nonnegative_estimated_cost", type_="check")
        batch_op.drop_constraint("ck_chat_messages_nonnegative_completion_tokens", type_="check")
        batch_op.drop_constraint("ck_chat_messages_nonnegative_prompt_tokens", type_="check")
    op.drop_column("chat_messages", "estimated_cost_usd")
    op.drop_column("chat_messages", "completion_tokens")
    op.drop_column("chat_messages", "prompt_tokens")
    op.drop_column("chat_sessions", "conversation_summary")

    with op.batch_alter_table("chat_sessions") as batch_op:
        batch_op.drop_constraint("fk_chat_sessions_user_id_users", type_="foreignkey")
        batch_op.alter_column(
            "user_id",
            existing_type=sa.Uuid(),
            nullable=True,
        )
        batch_op.create_foreign_key(
            "fk_chat_sessions_user_id_users",
            "users",
            ["user_id"],
            ["id"],
            ondelete="SET NULL",
        )
