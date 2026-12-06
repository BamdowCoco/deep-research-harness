"""运行接口：创建、列表、详情。

职责
    把 HTTP 请求翻译成服务调用，返回运行与步骤/来源。

为什么
    W1 创建即同步执行，便于本地演示与测试；接入 worker 后这里只负责入队，
    接口契约不变。这样前端可以先用同一套 API 开发。

边界
    参数校验在这里；预算、失败终态与落库在服务层。创建后只入队（``queued``），
    由 worker 认领执行；这样 API 不会被长任务拖住。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.db.models import Run
from app.db.session import get_session
from app.graph.planner import suggest_title
from app.services import runs as run_service
from app.services.settings import get_row as get_settings_row

router = APIRouter(prefix="/runs", tags=["runs"])


class CreateRunIn(BaseModel):
    topic: str = Field(min_length=2, max_length=500)
    max_steps: int | None = Field(default=None, ge=4, le=60)
    max_tokens: int | None = Field(default=None, ge=1000, le=2_000_000)
    max_cost_cents: int | None = Field(default=None, ge=1, le=100_000)
    allow_code: bool = False
    #: 默认关闭：标题由用户在界面上手动「生成标题」再决定是否采纳，
    #: 自动改名会把用户原话悄悄换掉（实测把「行业影响」改成「推理成本」）。
    auto_title: bool = False


class SuggestTitleIn(BaseModel):
    """生成标题建议的入参。"""

    topic: str = Field(min_length=2, max_length=500)


@router.post("/titles/suggest")
async def suggest_run_title(
    payload: SuggestTitleIn,
    session: AsyncSession = Depends(get_session),
) -> dict[str, str]:
    """给课题生成一个标题建议（不改库，采纳与否由用户决定）。"""
    row = await get_settings_row(session)
    if not row.llm_api_key:
        raise AppError(
            ErrorCode.LLM_NOT_CONFIGURED,
            "还没有配置模型 key，无法生成标题",
            status_code=409,
        )
    title = await suggest_title(payload.topic, (row.llm_base_url, row.llm_api_key, row.llm_model))
    if title is None:
        raise AppError(ErrorCode.UPSTREAM_ERROR, "标题生成失败，请重试", status_code=502)
    return {"title": title}


def _updated_at(run: Run) -> str | None:
    """最后一次状态变化的时间：结束 > 开始 > 创建。

    ``created_at`` 是排队时间，运行跑完几秒后它就不代表「更新」了。
    """
    moment = run.finished_at or run.started_at or run.created_at
    return moment.isoformat() if moment else None


def _serialize(run: Run) -> dict[str, Any]:
    return {
        "id": run.id,
        "topic": run.topic,
        "status": run.status,
        "steps": run.used_steps,
        "max_steps": run.budget_max_steps,
        "allow_code": run.allow_code,
        "tokens": run.used_tokens,
        "prompt_tokens": run.used_prompt_tokens,
        "completion_tokens": run.used_completion_tokens,
        "cache_hit_tokens": run.used_cache_hit_tokens,
        "max_tokens": run.budget_max_tokens,
        "cost_cents": run.used_cost_cents,
        "max_cost_cents": run.budget_max_cost_cents,
        "cancel_requested": run.cancel_requested,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "updated_at": _updated_at(run),
    }


@router.post("", status_code=201)
async def create_run(
    payload: CreateRunIn,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    run = await run_service.create_run(
        session,
        topic=payload.topic,
        max_steps=payload.max_steps,
        max_tokens=payload.max_tokens,
        max_cost_cents=payload.max_cost_cents,
        allow_code=payload.allow_code,
        auto_title=payload.auto_title,
    )
    return _serialize(run)


@router.get("")
async def list_runs(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    scope: str = Query(default="all", pattern="^(all|active|done)$"),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """分页返回运行：新创建的在前面，可按「进行中 / 已结束」筛选。"""
    items, total = await run_service.list_runs_page(
        session, limit=limit, offset=offset, scope=scope
    )
    # 「更新」时间按最近一次节点活动算：只看 runs 的 finished/started/created，
    # 运行期间会一直停在开始时刻，看起来像没动过。
    from sqlalchemy import func, select

    from app.db.models import RunStep

    latest: dict[str, Any] = {}
    if items:
        rows = (
            await session.execute(
                select(RunStep.run_id, func.max(RunStep.created_at))
                .where(RunStep.run_id.in_([run.id for run in items]))
                .group_by(RunStep.run_id)
            )
        ).all()
        latest = {run_id: moment for run_id, moment in rows}

    payload = []
    for run in items:
        data = _serialize(run)
        moment = latest.get(run.id)
        if moment is not None:
            data["updated_at"] = moment.isoformat()
        payload.append(data)
    return {
        "items": payload,
        "total": total,
        "limit": limit,
        "offset": offset,
        "scope": scope,
    }


@router.delete("/{run_id}", status_code=204)
async def delete_run(run_id: str, session: AsyncSession = Depends(get_session)) -> None:
    """删除运行及其步骤、来源、证据、报告与审批记录。"""
    await run_service.delete_run(session, run_id)


@router.post("/{run_id}/cancel")
async def cancel_run(
    run_id: str, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """请求取消：排队/待审批立即生效，运行中在下一个节点边界生效。"""
    return _serialize(await run_service.request_cancel(session, run_id))


@router.get("/{run_id}/evidence")
async def get_evidence(
    run_id: str, session: AsyncSession = Depends(get_session)
) -> list[dict[str, Any]]:
    """返回证据列表，供证据板渲染。"""
    return await run_service.get_evidence(session, run_id)


@router.get("/{run_id}/report")
async def get_report(run_id: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """返回报告正文、引用列表与可核查率。"""
    report = await run_service.get_report(session, run_id)
    return {
        "markdown": report.markdown,
        "citations": report.citations,
        "verified_ratio": report.verified_ratio,
    }


@router.get("/{run_id}")
async def get_run(run_id: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    run = await run_service.get_run(session, run_id)
    steps = await run_service.get_run_steps(session, run_id)
    sources = await run_service.get_run_sources(session, run_id)
    return {
        **_serialize(run),
        "steps_detail": [
            {
                "seq": s.seq,
                "node": s.node,
                "status": s.status,
                "latency_ms": s.latency_ms,
                # 真实起点：前端用它算「运行中的节点已经跑了多久」，
                # 不再靠页面自己计时（离开页面就清零，是假数字）
                "started_at": s.created_at.isoformat() if s.created_at else None,
                "tokens": s.tokens,
                "cost_cents": s.cost_cents,
                "output": s.output,
                "error": s.error,
            }
            for s in steps
        ],
        "sources": [{"url": s.url, "title": s.title, "domain": s.domain} for s in sources],
    }
