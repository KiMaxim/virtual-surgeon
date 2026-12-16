"""The angle the camera measured during a rehab set.

Revision ID: 0012_set_angle
Revises: 0011_uploads
"""

import sqlalchemy as sa
from alembic import op

revision = "0012_set_angle"
down_revision = "0011_uploads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("rehab_sets") as batch:
        batch.add_column(sa.Column("angle_deg", sa.Double(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("rehab_sets") as batch:
        batch.drop_column("angle_deg")
