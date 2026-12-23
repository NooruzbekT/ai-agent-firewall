"""intents.session и intents.cancel_reason: сеанс агента, создавший заявку, и причина отзыва

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("intents", sa.Column("cancel_reason", sa.Text(), nullable=True))
    op.add_column(
        "intents",
        sa.Column("session", sa.String(64), nullable=False, server_default="default"),
    )


def downgrade() -> None:
    with op.batch_alter_table("intents") as batch:
        batch.drop_column("session")
        batch.drop_column("cancel_reason")
