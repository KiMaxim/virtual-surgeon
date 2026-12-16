"""Uploaded files of any format; their pages are medical records.

Revision ID: 0011_uploads
Revises: 0010_forearm_only
"""

import sqlalchemy as sa
from alembic import op

revision = "0011_uploads"
down_revision = "0010_forearm_only"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "uploads",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("file_name", sa.String(200), nullable=False),
        sa.Column("mime", sa.String(100), nullable=False),
        sa.Column("relpath", sa.String(200), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False),
        sa.Column("pages", sa.Integer(), nullable=False),
    )
    op.create_index("ix_uploads_patient_id", "uploads", ["patient_id"])
    with op.batch_alter_table("medical_records") as batch:
        batch.add_column(sa.Column("upload_id", sa.String(32), nullable=True))
        batch.add_column(sa.Column("page_no", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_medical_records_upload_id", "uploads", ["upload_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("medical_records") as batch:
        batch.drop_constraint("fk_medical_records_upload_id", type_="foreignkey")
        batch.drop_column("page_no")
        batch.drop_column("upload_id")
    op.drop_index("ix_uploads_patient_id", "uploads")
    op.drop_table("uploads")
