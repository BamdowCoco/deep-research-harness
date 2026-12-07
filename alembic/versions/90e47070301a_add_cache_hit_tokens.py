"""add cache hit tokens

输入 token 里命中上下文缓存的部分单价只有未命中的 1/4，单独记一列才能按响应
里的 usage 算准钱；不记就只能把全部输入按未命中计价，系统性多算。

Revision ID: 90e47070301a
Revises: f5c2fc248a1c
Create Date: 2026-12-05 17:30:23.006389
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '90e47070301a'
down_revision: str | None = 'f5c2fc248a1c'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "runs",
        sa.Column("used_cache_hit_tokens", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("runs", "used_cache_hit_tokens")