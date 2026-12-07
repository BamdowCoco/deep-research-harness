"""add text source

Revision ID: e3efb2ca0ae9
Revises: 9b025bc1dfce
Create Date: 2026-12-07 01:41:41.908887
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'e3efb2ca0ae9'
down_revision: str | None = '9b025bc1dfce'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sources",
        sa.Column(
            "text_source", sa.String(length=16), nullable=False, server_default="body"
        ),
    )


def downgrade() -> None:
    op.drop_column("sources", "text_source")