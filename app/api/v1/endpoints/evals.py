"""评测接口：最近一次评测集结果 + 历史运行汇总。

职责
    把 ``evals/results/`` 里最新的一份评测结果和库里的历史汇总暴露给看板。

为什么读文件而不是建表
    评测结果是「一次跑的产物」，天然是快照；存文件便于 git 留档、便于对比两次改动。
    真要追趋势时再建表，现在没必要。

边界
    没跑过评测时返回 ``available: false``，前端据此提示命令，而不是显示一堆 0。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.services import evals as eval_service

router = APIRouter(prefix="/evals", tags=["evals"])

_RESULTS_DIR = Path(__file__).resolve().parents[4] / "evals" / "results"


@router.get("/latest")
async def latest_suite() -> dict[str, Any]:
    """返回最近一次评测集运行的结果。"""
    files = sorted(_RESULTS_DIR.glob("eval-*.json"))
    if not files:
        return {"available": False, "hint": "先跑 uv run python evals/run_eval.py"}

    payload = json.loads(files[-1].read_text(encoding="utf-8"))
    return {"available": True, "file": files[-1].name, **payload}


@router.get("/overview")
async def overview(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """对库里最近的运行做同样的汇总，反映「不看评测集时的真实情况」。"""
    return await eval_service.latest_runs_metrics(session, limit=200)