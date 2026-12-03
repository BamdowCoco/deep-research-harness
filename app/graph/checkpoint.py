"""LangGraph 断点存储：SQLite 文件（异步版）。

为什么用 SQLite 而不是 MySQL
    LangGraph 官方只提供 SQLite / Postgres 的 checkpointer；审批状态是「图执行到哪」
    的快照，不是业务真相（真相仍在 MySQL 的 runs/approvals），所以放本地文件即可。

边界
    单机文件，不支持多实例共享；将来多副本时换 Postgres，业务接口不变。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.core.config import get_settings

_saver: AsyncSqliteSaver | None = None
_cm: Any = None


async def get_checkpointer() -> AsyncSqliteSaver:
    """返回进程内共享的 checkpointer，首次调用时建库建表。"""
    global _saver, _cm
    if _saver is None:
        path = Path(get_settings().checkpoint_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        _cm = AsyncSqliteSaver.from_conn_string(str(path))
        _saver = await _cm.__aenter__()
        await _saver.setup()
    return _saver


async def close_checkpointer() -> None:
    """关闭底层连接，供测试或退出时清理。"""
    global _saver, _cm
    if _cm is not None:
        await _cm.__aexit__(None, None, None)
        _saver = None
        _cm = None
