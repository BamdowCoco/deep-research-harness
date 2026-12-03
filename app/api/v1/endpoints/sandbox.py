"""沙箱接口：给工作台与 worker 共用的执行入口。

边界
    仅开发环境用于调试；生产应由 worker 内部调用，不对公网暴露。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.tools.sandbox import execute_code

router = APIRouter(prefix="/sandbox", tags=["sandbox"])


class ExecuteIn(BaseModel):
    code: str = Field(min_length=1, max_length=20000)
    timeout_seconds: int | None = Field(default=None, ge=1, le=30)


@router.post("/execute")
async def execute(payload: ExecuteIn) -> dict[str, Any]:
    """执行一段代码，返回状态、stdout 与拦截原因。"""
    result = await execute_code(payload.code, timeout_seconds=payload.timeout_seconds)
    return {**result.as_dict(), "mode": get_settings().sandbox_mode}
