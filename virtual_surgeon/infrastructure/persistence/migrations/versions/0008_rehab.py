"""Rehabilitation: the prescribed program, sessions and the sets done in them.

Revision ID: 0008_rehab
Revises: 0007_agent_monitoring
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_rehab"
down_revision = "0007_agent_monitoring"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rehab_program_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("body_part", sa.String(16), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("sets", sa.Integer(), nullable=True),
        sa.Column("reps", sa.Integer(), nullable=True),
        sa.Column("hold_seconds", sa.Integer(), nullable=True),
        sa.Column("sessions_per_day", sa.Integer(), nullable=True),
        sa.Column("limits", sa.Text(), nullable=False),
        sa.Column("pain_limit", sa.Integer(), nullable=True),
        sa.Column("approved_by", sa.String(10), nullable=True),
        sa.Column("approved_on", sa.Date(), nullable=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("source_record_id", sa.Integer(), sa.ForeignKey("medical_records.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_rehab_program_items_patient_id", "rehab_program_items", ["patient_id"])
    op.create_table(
        "rehab_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("pain_before", sa.Integer(), nullable=False),
        sa.Column("pain_after", sa.Integer(), nullable=True),
        sa.Column("stop_reason", sa.String(20), nullable=True),
        sa.Column("completed", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_rehab_sessions_patient_id", "rehab_sessions", ["patient_id"])
    op.create_table(
        "rehab_sets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("rehab_sessions.id"), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("rehab_program_items.id"), nullable=False),
        sa.Column("set_no", sa.Integer(), nullable=False),
        sa.Column("reps_done", sa.Integer(), nullable=False),
        sa.Column("pain_during", sa.Integer(), nullable=True),
        sa.Column("counted_by", sa.String(8), nullable=False),
    )
    op.create_index("ix_rehab_sets_session_id", "rehab_sets", ["session_id"])


def downgrade() -> None:
    for table in ("rehab_sets", "rehab_sessions", "rehab_program_items"):
        op.drop_table(table)
