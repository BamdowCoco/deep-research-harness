"""审批用例：人工决定后恢复图、执行或跳过代码。

职责
    写审批状态；批准时用同一个 ``thread_id`` 恢复图，执行结果落 ``run_steps``。

边界
    - 审批不存在 404、已处理 409，重复点击不会执行第二次；
    - 执行失败不阻塞运行：结果写进步骤，运行仍算完成（报告里标注计算未成功）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.db.models import Approval, Evidence, Run, RunStatus, RunStep
from app.graph.approval import build_approval_graph
from app.graph.checkpoint import get_checkpointer


async def list_pending(session: AsyncSession, *, limit: int = 50) -> list[dict[str, Any]]:
    """列出待确认的代码执行。"""
    rows = (
        await session.execute(
            select(Approval, Run)
            .join(Run, Approval.run_id == Run.id)
            .where(Approval.status == "pending")
            .order_by(Approval.id.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": approval.id,
            "run_id": approval.run_id,
            "topic": run.topic,
            "code": approval.code,
            "created_at": approval.created_at.isoformat() if approval.created_at else None,
        }
        for approval, run in rows
    ]


async def decide(
    session: AsyncSession, *, approval_id: int, approved: bool, approver_id: str
) -> dict[str, Any]:
    """处理一次代码执行审批。

    :param session: 数据库会话。
    :param approval_id: 审批主键。
    :param approved: 是否批准执行。
    :param approver_id: 审批人。
    :return: ``{status, run_id, result}``。
    :raises AppError: 不存在 404 / 已处理 409。
    """
    approval = await session.get(Approval, approval_id)
    if approval is None:
        raise AppError(ErrorCode.NOT_FOUND, "审批不存在", status_code=404)
    if approval.status != "pending":
        raise AppError(ErrorCode.CONFLICT, "该审批已处理", status_code=409)

    graph = build_approval_graph(await get_checkpointer())
    config = {"configurable": {"thread_id": approval.thread_id}}
    try:
        result = await graph.ainvoke(
            Command(resume={"approved": approved, "approver_id": approver_id}), config
        )
    except Exception as exc:  # noqa: BLE001 - 断点丢失时给出明确冲突
        raise AppError(ErrorCode.CONFLICT, f"无法恢复审批：{exc}", status_code=409) from exc

    now = datetime.now()
    approval.status = "approved" if approved else "rejected"
    approval.approver_id = approver_id
    approval.decided_at = now
    approval.result = result.get("result")

    run = await session.get(Run, approval.run_id)
    if run is not None:
        from sqlalchemy import func

        # 审批步骤本身也要落成结果，否则页面上会一直显示「待确认」
        step = (
            await session.execute(
                select(RunStep)
                .where(RunStep.run_id == run.id, RunStep.node == "approval")
                .order_by(RunStep.seq.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if step is not None:
            step.status = "approved" if approved else "rejected"
            step.output = {**(step.output or {}), "approved": approved, "approver": approver_id}

        last_seq = (
            await session.execute(select(func.max(RunStep.seq)).where(RunStep.run_id == run.id))
        ).scalar() or 0
        session.add(
            RunStep(
                run_id=run.id,
                seq=last_seq + 1,
                node="sandbox",
                status="ok" if approved else "skipped",
                output=result.get("result") or {"approved": False},
            )
        )
        run.status = RunStatus.COMPLETED
        run.finished_at = now

    await session.commit()
    return {"status": approval.status, "run_id": approval.run_id, "result": approval.result}


async def build_compute_code(session: AsyncSession, run_id: str) -> str:
    """给审批页展示的示例代码：用证据相关度算均值。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :return: 可直接在沙箱执行的 Python 代码。
    """
    values = (
        (
            await session.execute(
                select(Evidence.relevance).where(Evidence.run_id == run_id).limit(20)
            )
        )
        .scalars()
        .all()
    )
    nums = [round(float(v), 4) for v in values] or [0.0]
    return (
        "import statistics\n"
        f"values = {nums}\n"
        "print('evidence_count', len(values))\n"
        "print('mean_relevance', round(statistics.mean(values), 4))"
    )
