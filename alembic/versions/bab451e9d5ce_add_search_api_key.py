"""add search api key

Revision ID: bab451e9d5ce
Revises: 90e47070301a
Create Date: 2026-12-05 19:51:15.503507
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'bab451e9d5ce'
down_revision: str | None = '90e47070301a'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "app_settings",
        sa.Column("search_api_key", sa.String(length=512), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("app_settings", "search_api_key")
