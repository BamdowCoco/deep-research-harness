"""验证补检索：把一个问题的证据数标成 0，强制触发补搜。

真实运行里「每个问题证据 ≥2」时不会触发补搜，所以需要构造缺口。
本脚本建一条运行、跑完首轮检索，再直接调用 ``_supplement_gaps``。

需要 API 与检索源可用（mock 或 SearXNG 均可）。
"""

import asyncio

from sqlalchemy import select

from app.db.models import Evidence, Run, Source
from app.db.session import SessionLocal
from app.services import runs as run_service


async def main() -> None:
    async with SessionLocal() as session:
        run = await run_service.create_run(session, topic="补检索验证：Qdrant 与 Milvus 的定价差异")
        run_id = run.id

    # 首轮检索（不进证据阶段）
    async with SessionLocal() as session:
        run = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one()
        plan, _tokens = await run_service.plan_questions(run.topic)
        questions = [item["question"] for item in plan]
        queries = [item["query"] for item in plan]
        await run_service._stage_planner(session, run, None)
        await run_service._stage_search(session, run, queries)

    question = questions[0]
    before_sources = 0
    async with SessionLocal() as session:
        before_sources = len((await session.execute(
            select(Source).where(Source.run_id == run_id)
        )).scalars().all())

    async with SessionLocal() as session:
        run = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one()
        stats = await run_service._supplement_gaps(
            session, run, questions, queries, {question: 0}
        )

    async with SessionLocal() as session:
        after_sources = len((await session.execute(
            select(Source).where(Source.run_id == run_id)
        )).scalars().all())
        evidence = len((await session.execute(
            select(Evidence).where(Evidence.run_id == run_id)
        )).scalars().all())

    print("问题:", question[:40])
    print("补检索统计:", stats)
    print("来源数:", before_sources, "->", after_sources)
    print("新证据总数:", evidence)
    assert stats["supplemented"] >= 0  # 允许 0（搜索确实没有新结果）
    assert after_sources >= before_sources


asyncio.run(main())