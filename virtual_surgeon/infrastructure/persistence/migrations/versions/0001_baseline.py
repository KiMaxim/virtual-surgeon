"""Baseline: the schema as it was before migrations were introduced (2026-12-12).

Revision ID: 0001_baseline
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patients",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("operated_side", sa.String(5), nullable=True),
        sa.Column("extension_target_deg", sa.Double(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "elbow_measurements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("arm", sa.String(8), nullable=False),
        sa.Column("side", sa.String(5), nullable=False),
        sa.Column("measured_at", sa.DateTime(), nullable=False),
        sa.Column("angle_deg", sa.Double(), nullable=False),
        sa.Column("target_deg", sa.Double(), nullable=False),
        sa.Column("deficit_deg", sa.Double(), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
    )
    op.create_index("ix_elbow_measurements_patient_id", "elbow_measurements", ["patient_id"])
    op.create_index("ix_elbow_measurements_measured_at", "elbow_measurements", ["measured_at"])
    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
    )
    op.create_index("ix_chat_sessions_patient_id", "chat_sessions", ["patient_id"])
    op.create_index("ix_chat_sessions_started_at", "chat_sessions", ["started_at"])
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("chat_id", sa.Integer(), sa.ForeignKey("chat_sessions.id"), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("safety_flags", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_chat_messages_chat_id", "chat_messages", ["chat_id"])


def downgrade() -> None:
    op.drop_table("chat_messages")
    op.drop_table("chat_sessions")
    op.drop_table("elbow_measurements")
    op.drop_table("patients")
