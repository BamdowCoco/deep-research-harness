"""运行事件流（SSE）。

职责
    按 ``run_id`` 推送节点事件：先回放已落库的 ``run_steps``，再轮询新步骤，
    运行到终态时发 ``done``。

为什么轮询数据库而不是 Redis 订阅
    步骤的真相在 MySQL；轮询直接读真相，不需要维护第二条数据通路。
    代价是 1 秒延迟，对“看执行进度”足够。

边界
    - run 不存在：开始前 404；
    - 客户端断开：每轮检查 ``is_disconnected``；
    - 空闲 5 分钟自动关闭，避免连接泄漏。
"""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.db.models import Run, RunStep
from app.db.session import SessionLocal

router = APIRouter(prefix="/runs", tags=["events"])

_TERMINAL = {"completed", "failed", "cancelled", "budget_exhausted"}
_MAX_IDLE_SECONDS = 300


@router.get("/{run_id}/events")
async def stream_events(run_id: str, request: Request) -> StreamingResponse:
    """以 ``text/event-stream`` 推送一次运行的节点事件。"""
    async with SessionLocal() as session:
        if await session.get(Run, run_id) is None:
            raise AppError(ErrorCode.NOT_FOUND, "运行不存在", status_code=404)

    async def generate():
        last_seq = int(request.headers.get("last-event-id") or 0)
        idle = 0
        while True:
            if await request.is_disconnected():
                break

            async with SessionLocal() as session:
                steps = (
                    (
                        await session.execute(
                            select(RunStep)
                            .where(RunStep.run_id == run_id, RunStep.seq > last_seq)
                            .order_by(RunStep.seq)
                        )
                    )
                    .scalars()
                    .all()
                )
                run = await session.get(Run, run_id)

            if run is None:
                break

            for step in steps:
                last_seq = step.seq
                payload = {
                    "seq": step.seq,
                    "node": step.node,
                    "status": step.status,
                    "output": step.output,
                }
                data = json.dumps(payload, ensure_ascii=False)
                yield f"id: {step.seq}\nevent: step\ndata: {data}\n\n"

            if run.status in _TERMINAL:
                yield f"event: done\ndata: {json.dumps({'status': run.status})}\n\n"
                break

            await asyncio.sleep(1)
            idle += 1
            if idle > _MAX_IDLE_SECONDS:
                break

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
