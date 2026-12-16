"""Medical records (X-rays and documents added by photo); chat messages can point at a record.

Revision ID: 0003_medical_records
Revises: 0002_photos_and_observations
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_medical_records"
down_revision = "0002_photos_and_observations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "medical_records",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("photo_id", sa.String(32), sa.ForeignKey("photos.id"), nullable=True),
        sa.Column("added_at", sa.DateTime(), nullable=False),
        sa.Column("record_date", sa.Date(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("text_checked", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
    )
    op.create_index("ix_medical_records_patient_id", "medical_records", ["patient_id"])
    with op.batch_alter_table("chat_messages") as batch:
        batch.add_column(sa.Column("record_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_chat_messages_record_id", "medical_records", ["record_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("chat_messages") as batch:
        batch.drop_constraint("fk_chat_messages_record_id", type_="foreignkey")
        batch.drop_column("record_id")
    op.drop_table("medical_records")
