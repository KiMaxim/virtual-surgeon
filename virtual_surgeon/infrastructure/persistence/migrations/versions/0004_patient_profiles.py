"""Patient profiles: the patient's surgery (condition pack) and their own history.

Revision ID: 0004_patient_profiles
Revises: 0003_medical_records
"""

import sqlalchemy as sa
from alembic import op

revision = "0004_patient_profiles"
down_revision = "0003_medical_records"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patient_profiles",
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), primary_key=True),
        sa.Column("condition_id", sa.String(64), nullable=True),
        sa.Column("history_md", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("patient_profiles")
