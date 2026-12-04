"""评测：把评测集跑成一组可比的数字。

职责
    - 逐题创建运行、执行、收集结果；
    - 汇总成固定几个指标，供命令行与评测看板共用同一套口径。

为什么指标只有这几个
    完成率、可核查率、引用数、成本、P95、沙箱拦截率——都能机械算出来，不掺主观打分。
    做不到客观的（例如「结论对不对」）先不算，避免自己给自己评语。

边界
    用 mock 检索时，这组数字衡量的是**流水线本身**（拆题 / 取证 / 写作 / 校验 / 预算），
    不是模型能力；换成真实检索与模型后，同一套脚本仍然可用，数字才有横向可比性。
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Evidence, Report, Run, RunStatus, RunStep, Source
from app.services.runs import create_run, execute_run, get_evidence

SessionFactory = Callable[[], Any]


async def run_one(session: AsyncSession, question: dict[str, Any]) -> dict[str, Any]:
    """跑一道题并收集这一题的全部数字。

    :param session: 数据库会话。
    :param question: 评测题，需含 ``id`` / ``cat`` / ``topic`` / ``expect_min_citations``。
    :return: 单题结果行；失败时 ``status`` 记录终态，其余计数为 0。
    """
    run = await create_run(session, topic=question["topic"])
    summary = await execute_run(session, run)

    # 重新读一遍：execute_run 里的对象可能已被 expire
    stored = await session.get(Run, run.id)
    assert stored is not None
    report = (
        await session.execute(select(Report).where(Report.run_id == run.id))
    ).scalar_one_or_none()
    sources = (
        await session.execute(select(Source).where(Source.run_id == run.id))
    ).scalars().all()
    evidence = await get_evidence(session, run.id)

    citations = report.citations if report else []
    return {
        "id": question["id"],
        "cat": question["cat"],
        "topic": question["topic"],
        "run_id": run.id,
        "status": stored.status,
        "elapsed_ms": summary.get("elapsed_ms", 0),
        "steps": stored.used_steps,
        "sources": len(sources),
        "evidence": len(evidence),
        "citations": len(citations or []),
        "verified_ratio": report.verified_ratio if report else 0.0,
        "cost_cents": stored.used_cost_cents,
        "tokens": stored.used_tokens,
        "meets_expectation": len(citations or []) >= int(question.get("expect_min_citations", 0)),
    }


def _percentile(values: list[int], p: float) -> int:
    """取分位数（最近秩法），空列表返回 0。"""
    if not values:
        return 0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil(p / 100 * len(ordered)) - 1))
    return ordered[rank]


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """把单题结果汇总成看板口径。

    :param rows: :func:`run_one` 的结果列表。
    :return: 指标字典；完成率按「状态为 completed」算，可核查率只统计已完成且有报告的题。
    """
    total = len(rows)
    completed = [r for r in rows if r["status"] == RunStatus.COMPLETED]
    latencies = [int(r["elapsed_ms"]) for r in rows]
    verifiable = [float(r["verified_ratio"]) for r in completed]

    by_cat: dict[str, dict[str, Any]] = {}
    for row in rows:
        bucket = by_cat.setdefault(row["cat"], {"total": 0, "completed": 0, "citations": 0})
        bucket["total"] += 1
        bucket["completed"] += 1 if row["status"] == RunStatus.COMPLETED else 0
        bucket["citations"] += int(row["citations"])

    return {
        "total": total,
        "completed": len(completed),
        "completion_rate": round(len(completed) / total, 4) if total else 0.0,
        "verified_ratio_mean": round(sum(verifiable) / len(verifiable), 4) if verifiable else 0.0,
        "citations_mean": round(sum(r["citations"] for r in rows) / total, 2) if total else 0.0,
        "expectation_rate": round(
            sum(1 for r in rows if r["meets_expectation"]) / total, 4
        )
        if total
        else 0.0,
        "cost_cents_mean": round(sum(r["cost_cents"] for r in rows) / total, 2) if total else 0.0,
        "tokens_mean": round(sum(r["tokens"] for r in rows) / total, 2) if total else 0.0,
        "latency_p50_ms": _percentile(latencies, 50),
        "latency_p95_ms": _percentile(latencies, 95),
        "by_category": by_cat,
    }


async def sandbox_stats(session: AsyncSession) -> dict[str, Any]:
    """统计历史运行里的沙箱执行情况（成功率 / 拦截率）。

    数据来自 ``run_steps`` 的 sandbox 节点：拦截与超时由步骤 output 里的 status 区分。
    """
    steps = (
        await session.execute(select(RunStep).where(RunStep.node == "sandbox"))
    ).scalars().all()

    calls = 0
    blocked = 0
    skipped = 0
    for step in steps:
        if step.status == "skipped":
            skipped += 1
            continue
        calls += 1
        status = (step.output or {}).get("status")
        if status in {"blocked", "timeout", "error"}:
            blocked += 1

    return {
        "calls": calls,
        "blocked": blocked,
        "skipped": skipped,
        "block_rate": round(blocked / calls, 4) if calls else 0.0,
        "success_rate": round((calls - blocked) / calls, 4) if calls else 0.0,
    }


async def run_suite(
    session_factory: SessionFactory, questions: list[dict[str, Any]]
) -> dict[str, Any]:
    """按评测集逐题执行并汇总。

    :param session_factory: 产生 ``AsyncSession`` 的工厂（每道题一个会话，避免状态串味）。
    :param questions: 评测题列表。
    :return: ``{"rows": [...], "summary": {...}, "sandbox": {...}}``。
    """
    rows: list[dict[str, Any]] = []
    for question in questions:
        async with session_factory() as session:
            rows.append(await run_one(session, question))

    async with session_factory() as session:
        sandbox = await sandbox_stats(session)

    return {"rows": rows, "summary": summarize(rows), "sandbox": sandbox}


async def latest_runs_metrics(session: AsyncSession, *, limit: int = 200) -> dict[str, Any]:
    """给看板用：直接对最近若干次运行做同样的汇总，不依赖跑过评测集。

    来源数与证据数用两条分组查询一次取回，不按运行逐条查，避免 N+1。
    """
    from sqlalchemy import func

    runs = (
        await session.execute(select(Run).order_by(Run.created_at.desc()).limit(limit))
    ).scalars().all()
    run_ids = [run.id for run in runs]

    source_counts = dict(
        (
            await session.execute(
                select(Source.run_id, func.count())
                .where(Source.run_id.in_(run_ids))
                .group_by(Source.run_id)
            )
        ).all()
    )
    evidence_counts = dict(
        (
            await session.execute(
                select(Evidence.run_id, func.count())
                .where(Evidence.run_id.in_(run_ids))
                .group_by(Evidence.run_id)
            )
        ).all()
    )
    reports = {
        report.run_id: report
        for report in (
            await session.execute(select(Report).where(Report.run_id.in_(run_ids)))
        ).scalars().all()
    }

    rows: list[dict[str, Any]] = []
    for run in runs:
        report = reports.get(run.id)
        elapsed_ms = 0
        if run.started_at and run.finished_at:
            elapsed_ms = int((run.finished_at - run.started_at).total_seconds() * 1000)
        rows.append(
            {
                "id": run.id,
                "cat": "history",
                "topic": run.topic,
                "run_id": run.id,
                "status": run.status,
                "elapsed_ms": elapsed_ms,
                "steps": run.used_steps,
                "sources": int(source_counts.get(run.id, 0)),
                "evidence": int(evidence_counts.get(run.id, 0)),
                "citations": len((report.citations or []) if report else []),
                "verified_ratio": report.verified_ratio if report else 0.0,
                "cost_cents": run.used_cost_cents,
                "tokens": run.used_tokens,
                "meets_expectation": True,
            }
        )
    return {"rows": rows, "summary": summarize(rows), "sandbox": await sandbox_stats(session)}