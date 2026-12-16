"""Back to the forearm/elbow case only (user decision 2026-12-15): drop the operated-limb and joint columns.

The patient's details and report facts from 0009 stay. Every saved reading was an elbow reading.

Revision ID: 0010_forearm_only
Revises: 0009_limbs_details_report_facts
"""

import sqlalchemy as sa
from alembic import op

revision = "0010_forearm_only"
down_revision = "0009_limbs_details_report_facts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("elbow_measurements") as batch:
        batch.drop_column("joint")
    with op.batch_alter_table("patients") as batch:
        batch.drop_column("operated_limb")


def downgrade() -> None:
    with op.batch_alter_table("patients") as batch:
        batch.add_column(sa.Column("operated_limb", sa.String(16), nullable=True))
    with op.batch_alter_table("elbow_measurements") as batch:
        batch.add_column(sa.Column("joint", sa.String(8), nullable=False, server_default="elbow"))
