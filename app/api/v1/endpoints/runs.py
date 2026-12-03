"""运行接口：创建即执行（W1 同步版），查询列表与详情。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Run
from app.db.session import get_session
from app.services import runs as run_service

router = APIRouter(prefix="/runs", tags=["runs"])


class CreateRunIn(BaseModel):
    topic: str = Field(min_length=2, max_length=500)
    max_steps: int | None = Field(default=None, ge=4, le=60)


def _serialize(run: Run) -> dict[str, Any]:
    return {
        "id": run.id,
        "topic": run.topic,
        "status": run.status,
        "steps": run.used_steps,
        "max_steps": run.budget_max_steps,
        "cost_cents": run.used_cost_cents,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }


@router.post("", status_code=201)
async def create_run(
    payload: CreateRunIn,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    run = await run_service.create_run(session, topic=payload.topic, max_steps=payload.max_steps)
    summary = await run_service.execute_run(session, run)
    return {**_serialize(run), "summary": summary}


@router.get("")
async def list_runs(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    return [_serialize(run) for run in await run_service.list_runs(session)]


@router.get("/{run_id}")
async def get_run(run_id: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    run = await run_service.get_run(session, run_id)
    steps = await run_service.get_run_steps(session, run_id)
    sources = await run_service.get_run_sources(session, run_id)
    return {
        **_serialize(run),
        "steps": [
            {
                "seq": s.seq,
                "node": s.node,
                "status": s.status,
                "latency_ms": s.latency_ms,
                "output": s.output,
                "error": s.error,
            }
            for s in steps
        ],
        "sources": [{"url": s.url, "title": s.title, "domain": s.domain} for s in sources],
    }
