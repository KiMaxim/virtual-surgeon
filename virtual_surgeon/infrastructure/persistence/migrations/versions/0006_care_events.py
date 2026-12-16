"""The shared record's journal: what each agent did, where the fact came from, and a pointer to its row.

Revision ID: 0006_care_events
Revises: 0005_intro_seen
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_care_events"
down_revision = "0005_intro_seen"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "care_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("agent", sa.String(16), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("data_json", sa.Text(), nullable=False),
        sa.Column("ref_table", sa.String(40), nullable=True),
        sa.Column("ref_id", sa.Integer(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_care_events_patient_id_occurred_at", "care_events", ["patient_id", "occurred_at"])


def downgrade() -> None:
    op.drop_index("ix_care_events_patient_id_occurred_at", table_name="care_events")
    op.drop_table("care_events")
