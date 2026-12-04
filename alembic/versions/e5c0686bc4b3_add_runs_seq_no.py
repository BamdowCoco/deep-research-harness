"""add runs seq_no

Revision ID: e5c0686bc4b3
Revises: b4bfa200e65a
Create Date: 2026-12-04 18:06:38.431329

MySQL 要求 AUTO_INCREMENT 列同时是某个索引的第一列，且只能有一个；
所以分三步：加可空列 → 建唯一索引 → 再改成 AUTO_INCREMENT NOT NULL。
已有行的值由 MySQL 按物理顺序补齐。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5c0686bc4b3"
down_revision: str | None = "b4bfa200e65a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("seq_no", sa.BigInteger(), nullable=True))
    op.create_index("uq_runs_seq_no", "runs", ["seq_no"], unique=True)
    op.execute("ALTER TABLE runs MODIFY COLUMN seq_no BIGINT NOT NULL AUTO_INCREMENT")


def downgrade() -> None:
    op.drop_index("uq_runs_seq_no", table_name="runs")
    op.drop_column("runs", "seq_no")