"""add auto title

Revision ID: 9b025bc1dfce
Revises: bab451e9d5ce
Create Date: 2026-12-06 02:55:44.669692
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '9b025bc1dfce'
down_revision: str | None = 'bab451e9d5ce'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "runs",
        sa.Column("auto_title", sa.Boolean(), nullable=False, server_default=sa.text("1")),
    )


def downgrade() -> None:
    op.drop_column("runs", "auto_title")