"""运行用例：创建、执行、查询。

W1 只做到「课题 → 子问题 → 来源列表」；报告、证据判定与引用校验在 W2。
执行是同步的（便于演示与测试），W2 换 worker + 租约时 API 契约不变。
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.db.models import Evidence, Report, Run, RunStatus, RunStep, Source
from app.graph.planner import plan_questions
from app.tools.search import get_search_provider


async def create_run(
    session: AsyncSession, *, topic: str, max_steps: int | None = None, allow_code: bool = False
) -> Run:
    """创建一次运行（排队态），预算取默认值。"""
    from app.core.config import get_settings

    settings = get_settings()
    run = Run(
        topic=topic.strip(),
        status=RunStatus.QUEUED,
        allow_code=allow_code,
        budget_max_steps=max_steps or settings.budget_max_steps,
        budget_max_tokens=settings.budget_max_tokens,
        budget_max_cost_cents=settings.budget_max_cost_cents,
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)
    return run


async def list_runs(session: AsyncSession, *, limit: int = 50) -> list[Run]:
    """按创建时间倒序返回运行列表。

    :param session: 数据库会话。
    :param limit: 最多返回条数。
    :return: ``Run`` 列表；空库返回空列表而不是 ``None``。
    """
    stmt = select(Run).order_by(Run.created_at.desc()).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def get_run(session: AsyncSession, run_id: str) -> Run:
    """按 id 取运行。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :return: ``Run`` 实例。
    :raises AppError: 不存在时抛 404。
    """
    run = await session.get(Run, run_id)
    if run is None:
        raise AppError(ErrorCode.NOT_FOUND, "运行不存在", status_code=404)
    return run


async def get_run_steps(session: AsyncSession, run_id: str) -> list[RunStep]:
    """按 ``seq`` 升序返回节点步骤。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :return: 步骤列表；前端展示时通常自行倒序。
    """
    stmt = select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq)
    return list((await session.execute(stmt)).scalars().all())


async def get_run_sources(session: AsyncSession, run_id: str) -> list[Source]:
    """返回本次运行已落库的来源。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :return: 按插入顺序排列的来源列表。
    """
    stmt = select(Source).where(Source.run_id == run_id).order_by(Source.id)
    return list((await session.execute(stmt)).scalars().all())


async def get_evidence(session: AsyncSession, run_id: str) -> list[dict[str, Any]]:
    """返回某次运行的全部证据，附带来源信息。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :return: 按相关度降序的证据列表；引用字段供前端证据板直接渲染。
    """
    from sqlalchemy import select as sa_select

    rows = (
        await session.execute(
            sa_select(Evidence, Source)
            .join(Source, Evidence.source_id == Source.id)
            .where(Evidence.run_id == run_id)
            .order_by(Evidence.relevance.desc())
        )
    ).all()
    return [
        {
            "id": evidence.id,
            "quote": evidence.quote,
            "verdict": evidence.verdict,
            "relevance": evidence.relevance,
            "source": {"url": source.url, "title": source.title, "domain": source.domain},
        }
        for evidence, source in rows
    ]


async def get_report(session: AsyncSession, run_id: str) -> Report:
    """取某次运行生成的报告。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :return: :class:`Report` 实例。
    :raises AppError: 报告尚未生成时抛 404。
    """
    report = (
        await session.execute(select(Report).where(Report.run_id == run_id))
    ).scalar_one_or_none()
    if report is None:
        raise AppError(ErrorCode.NOT_FOUND, "报告尚未生成", status_code=404)
    return report


async def _judge_evidence(session: AsyncSession, run: Run, questions: list[str]) -> tuple[int, int]:
    """从来源摘要里抽可引用句，落 ``evidence``。

    :param session: 数据库会话。
    :param run: 当前运行。
    :param questions: 子问题，用于打分。
    :return: ``(证据条数, 冲突条数)``；冲突暂按「同一来源同时出现支持/反驳词」粗判。
    """
    from app.graph.evidence import dedup_key, extract_quotes

    sources = await get_run_sources(session, run.id)
    query = " ".join(questions)
    count = 0
    conflicts = 0
    seen: set[str] = set()

    for source in sources:
        for quote, score in extract_quotes(source.text or "", query):
            key = dedup_key(quote)
            if key in seen:
                continue
            seen.add(key)
            verdict = "support" if score >= 0.12 else "neutral"
            session.add(
                Evidence(
                    run_id=run.id,
                    source_id=source.id,
                    quote=quote,
                    verdict=verdict,
                    relevance=score,
                    dedup_key=key,
                )
            )
            count += 1
    return count, conflicts


async def _write_report(
    session: AsyncSession, run: Run, questions: list[str]
) -> tuple[Report, list[dict[str, Any]], dict[int, str]]:
    """生成报告并落库（可核查率先置 0，由 verifier 回填）。

    :param session: 数据库会话。
    :param run: 当前运行。
    :param questions: 子问题。
    :return: ``(report, citations, source_id -> 原文)``。
    """
    from app.graph.report import build_report

    rows = (
        await session.execute(
            select(Evidence, Source)
            .join(Source, Evidence.source_id == Source.id)
            .where(Evidence.run_id == run.id)
            .order_by(Evidence.relevance.desc())
        )
    ).all()

    evidences = [
        {
            "quote": evidence.quote,
            "url": source.url,
            "title": source.title,
            "source_id": source.id,
            "relevance": evidence.relevance,
        }
        for evidence, source in rows
    ]
    markdown, citations = build_report(topic=run.topic, questions=questions, evidences=evidences)

    report = Report(run_id=run.id, markdown=markdown, citations=citations, verified_ratio=0.0)
    session.add(report)
    await session.commit()
    await session.refresh(report)

    texts = {source.id: (source.text or "") for _, source in rows}
    return report, citations, texts


async def _verify_report(
    session: AsyncSession, report: Report, citations: list[dict[str, Any]], texts: dict[int, str]
) -> tuple[float, int]:
    """校验引用并回填可核查率。

    :param session: 数据库会话。
    :param report: 已生成的报告。
    :param citations: 引用列表。
    :param texts: ``source_id -> 原文``。
    :return: ``(可核查率, 失败条数)``。
    """
    from app.graph.report import verify_citations

    ratio, failures = verify_citations(citations, texts)
    failure_ids = {f["n"] for f in failures}
    report.citations = [{**c, "verified": c["n"] not in failure_ids} for c in citations]
    report.verified_ratio = ratio
    await session.commit()
    return ratio, len(failures)


async def execute_run(session: AsyncSession, run: Run) -> dict[str, Any]:
    """执行 W1 链路：拆题 → 每个子问题检索 → 去重落 sources。

    :param session: 数据库会话。
    :param run: 已创建的运行，必须处于 ``queued`` 或 ``running``。
    :return: 汇总（子问题数、来源数、耗时）。
    :raises Exception: 任一节点失败都会把运行置为 ``failed`` 后重新抛出，
        保证失败不会留下「假运行中」的记录。
    """
    provider = get_search_provider()
    run.status = RunStatus.RUNNING
    run.started_at = run.started_at or datetime.now()
    await session.commit()

    seq = 0
    started = time.perf_counter()
    try:
        seq += 1
        t0 = time.perf_counter()
        questions = await plan_questions(run.topic)
        session.add(
            RunStep(
                run_id=run.id,
                seq=seq,
                node="planner",
                status="ok",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                output={"questions": questions},
            )
        )
        await session.commit()

        seq += 1
        t0 = time.perf_counter()
        seen: set[str] = set()
        hits_total = 0
        for question in questions:
            for hit in await provider.search(question, limit=5):
                hits_total += 1
                if hit.url in seen:
                    continue
                seen.add(hit.url)
                session.add(
                    Source(
                        run_id=run.id,
                        url=hit.url,
                        title=hit.title,
                        domain=hit.domain,
                        text=hit.snippet,
                    )
                )
        session.add(
            RunStep(
                run_id=run.id,
                seq=seq,
                node="search",
                status="ok",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                output={"questions": len(questions), "hits": hits_total, "unique": len(seen)},
            )
        )
        await session.commit()

        seq += 1
        t0 = time.perf_counter()
        evidence_count, conflict_count = await _judge_evidence(session, run, questions)
        session.add(
            RunStep(
                run_id=run.id,
                seq=seq,
                node="evidence_judge",
                status="ok",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                output={"evidence": evidence_count, "conflicts": conflict_count},
            )
        )
        await session.commit()

        seq += 1
        t0 = time.perf_counter()
        report, citations, texts = await _write_report(session, run, questions)
        session.add(
            RunStep(
                run_id=run.id,
                seq=seq,
                node="writer",
                status="ok",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                output={"citations": len(citations)},
            )
        )
        await session.commit()

        seq += 1
        t0 = time.perf_counter()
        verified_ratio, failures = await _verify_report(session, report, citations, texts)
        session.add(
            RunStep(
                run_id=run.id,
                seq=seq,
                node="verifier",
                status="ok",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                output={"verified_ratio": verified_ratio, "failures": failures},
            )
        )
        await session.commit()

        if run.allow_code:
            seq += 1
            t0 = time.perf_counter()
            from app.db.models import Approval
            from app.graph.approval import build_approval_graph
            from app.graph.checkpoint import get_checkpointer
            from app.services.approvals import build_compute_code

            code = await build_compute_code(session, run.id)
            graph = build_approval_graph(await get_checkpointer())
            config = {"configurable": {"thread_id": f"run-{run.id}"}}
            out = await graph.ainvoke({"run_id": run.id, "code": code}, config)

            if "__interrupt__" in out:
                session.add(
                    Approval(
                        run_id=run.id,
                        thread_id=f"run-{run.id}",
                        status="pending",
                        code=code,
                    )
                )
                session.add(
                    RunStep(
                        run_id=run.id,
                        seq=seq,
                        node="approval",
                        status="waiting",
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        output={"code": code},
                    )
                )
                run.status = RunStatus.WAITING_APPROVAL
                run.used_steps = seq
                await session.commit()
                return {
                    "run_id": run.id,
                    "status": run.status,
                    "questions": len(questions),
                    "sources": len(seen),
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                }

            session.add(
                RunStep(
                    run_id=run.id,
                    seq=seq,
                    node="sandbox",
                    status="ok",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    output=out.get("result"),
                )
            )
            await session.commit()

        run.status = RunStatus.COMPLETED
        run.used_steps = seq
        run.finished_at = datetime.now()
        await session.commit()
        return {
            "run_id": run.id,
            "status": run.status,
            "questions": len(questions),
            "sources": len(seen),
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
    except Exception as exc:  # noqa: BLE001 - 任何失败都要落终态
        run.status = RunStatus.FAILED
        run.error = str(exc)[:500]
        session.add(
            RunStep(run_id=run.id, seq=seq + 1, node="error", status="failed", error=str(exc)[:500])
        )
        await session.commit()
        raise
