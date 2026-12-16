"""Patient profiles remember when the first-launch intro was seen.

Revision ID: 0005_intro_seen
Revises: 0004_patient_profiles
"""

import sqlalchemy as sa
from alembic import op

revision = "0005_intro_seen"
down_revision = "0004_patient_profiles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("patient_profiles") as batch:
        batch.add_column(sa.Column("intro_seen_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("patient_profiles") as batch:
        batch.drop_column("intro_seen_at")
