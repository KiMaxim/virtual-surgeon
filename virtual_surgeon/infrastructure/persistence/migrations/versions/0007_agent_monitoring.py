"""The observer's tables: agent turns, model calls and findings. Numbers, rule names and references only.

Revision ID: 0007_agent_monitoring
Revises: 0006_care_events
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_agent_monitoring"
down_revision = "0006_care_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_turns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("ref_table", sa.String(40), nullable=True),
        sa.Column("ref_id", sa.Integer(), nullable=True),
        sa.Column("reply_chars", sa.Integer(), nullable=False),
        sa.Column("warning_shown", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_agent_turns_started_at", "agent_turns", ["started_at"])
    op.create_table(
        "agent_calls",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("turn_id", sa.Integer(), sa.ForeignKey("agent_turns.id"), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("first_chunk_ms", sa.Double(), nullable=True),
        sa.Column("total_ms", sa.Double(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("turn_limit", sa.Integer(), nullable=False),
        sa.Column("empty", sa.Boolean(), nullable=False),
        sa.Column("error", sa.String(80), nullable=True),
    )
    op.create_index("ix_agent_calls_turn_id", "agent_calls", ["turn_id"])
    op.create_table(
        "agent_findings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("turn_id", sa.Integer(), sa.ForeignKey("agent_turns.id"), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("source", sa.String(8), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("rule", sa.String(40), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("detail", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_agent_findings_turn_id", "agent_findings", ["turn_id"])


def downgrade() -> None:
    for table in ("agent_findings", "agent_calls", "agent_turns"):
        op.drop_table(table)
