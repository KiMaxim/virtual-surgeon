"""Photos and camera observations; chat messages can point at an observation.

Revision ID: 0002_photos_and_observations
Revises: 0001_baseline
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_photos_and_observations"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "photos",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("taken_at", sa.DateTime(), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("relpath", sa.String(200), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
    )
    op.create_index("ix_photos_patient_id", "photos", ["patient_id"])
    op.create_table(
        "observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("photo_id", sa.String(32), sa.ForeignKey("photos.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("findings_json", sa.Text(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("safety_matched", sa.Text(), nullable=False),
    )
    op.create_index("ix_observations_patient_id", "observations", ["patient_id"])
    op.create_index("ix_observations_created_at", "observations", ["created_at"])
    with op.batch_alter_table("chat_messages") as batch:
        batch.add_column(sa.Column("observation_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_chat_messages_observation_id", "observations", ["observation_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("chat_messages") as batch:
        batch.drop_constraint("fk_chat_messages_observation_id", type_="foreignkey")
        batch.drop_column("observation_id")
    op.drop_table("observations")
    op.drop_table("photos")
