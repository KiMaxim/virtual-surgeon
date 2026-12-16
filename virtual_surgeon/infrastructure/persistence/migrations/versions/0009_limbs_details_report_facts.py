"""Any operated limb, the patient's own details, and medical facts read from reports.

Revision ID: 0009_limbs_details_report_facts
Revises: 0008_rehab
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_limbs_details_report_facts"
down_revision = "0008_rehab"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("patients") as batch:
        batch.add_column(sa.Column("operated_limb", sa.String(16), nullable=True))
    with op.batch_alter_table("elbow_measurements") as batch:
        batch.add_column(sa.Column("joint", sa.String(8), nullable=False, server_default="elbow"))
    with op.batch_alter_table("patient_profiles") as batch:
        batch.add_column(sa.Column("full_name", sa.String(120), nullable=False, server_default=""))
        batch.add_column(sa.Column("date_of_birth", sa.Date(), nullable=True))
        batch.add_column(sa.Column("country", sa.String(120), nullable=False, server_default=""))
        batch.add_column(sa.Column("surgery_date", sa.Date(), nullable=True))
        batch.add_column(sa.Column("activity", sa.String(120), nullable=False, server_default=""))
    op.create_table(
        "report_facts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("record_id", sa.Integer(), sa.ForeignKey("medical_records.id"), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_report_facts_patient_id", "report_facts", ["patient_id"])
    op.create_index("ix_report_facts_record_id", "report_facts", ["record_id"])
    # The first patient's surgery (the forearm condition pack) was on the forearm.
    op.execute(
        "UPDATE patients SET operated_limb = 'forearm' WHERE operated_limb IS NULL AND id IN "
        "(SELECT patient_id FROM patient_profiles WHERE condition_id = 'forearm-orif')"
    )


def downgrade() -> None:
    op.drop_index("ix_report_facts_record_id", "report_facts")
    op.drop_index("ix_report_facts_patient_id", "report_facts")
    op.drop_table("report_facts")
    with op.batch_alter_table("patient_profiles") as batch:
        for column in ("activity", "surgery_date", "country", "date_of_birth", "full_name"):
            batch.drop_column(column)
    with op.batch_alter_table("elbow_measurements") as batch:
        batch.drop_column("joint")
    with op.batch_alter_table("patients") as batch:
        batch.drop_column("operated_limb")
