"""验证冲突检测的落地：造两条互相矛盾的证据，跑写作，检查报告里出现「争议与分歧」。

不依赖外部检索与模型（用规则写作路径），所以结果确定。
跑完会删掉测试运行。
"""

import asyncio

from sqlalchemy import select, update

from app.db.models import Evidence, Run, Source
from app.db.session import SessionLocal
from app.services import runs as run_service

QUESTION = "Qdrant 的内存占用相对 Milvus 如何？"

QUOTES = [
    ("Qdrant 的内存占用约为 Milvus 的 60%，在中小规模下更省资源。", 1),
    ("Qdrant 的内存占用约为 Milvus 的 80%，两者差距并不明显。", 2),
]


async def main() -> None:
    async with SessionLocal() as session:
        run = await run_service.create_run(session, topic="冲突检测验证：Qdrant 与 Milvus 内存占用")
        run_id = run.id

    async with SessionLocal() as session:
        run = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one()
        sources = []
        for _, order in QUOTES:
            source = Source(
                run_id=run.id,
                url=f"https://example.org/conflict-{order}",
                title=f"来源 {order}",
                domain="example.org",
                text="占位正文，冲突检测只看证据句。",
            )
            session.add(source)
            sources.append(source)
        await session.flush()

        for index, (quote, _) in enumerate(QUOTES):
            session.add(
                Evidence(
                    run_id=run.id,
                    source_id=sources[index].id,
                    quote=quote,
                    question=QUESTION,
                    verdict="support",
                    relevance=0.5,
                    dedup_key=f"conflict-check-{index}",
                )
            )
        await session.commit()

    async with SessionLocal() as session:
        run = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one()
        report, citations, _texts, conflicts = await run_service._write_report(
            session, run, [QUESTION], None
        )

    markdown = report.markdown
    print("检出冲突:", len(conflicts))
    for conflict in conflicts:
        print("  类型:", conflict["type"], "| 相似度:", conflict["similarity"])
    print("报告含「争议与分歧」:", "## 争议与分歧" in markdown)
    assert conflicts, "这两句明显矛盾，应该被检出"
    assert "## 争议与分歧" in markdown, "检测到冲突后，报告里必须有对应小节"
    section = markdown[markdown.index("## 争议与分歧") :]
    print("--- 小节内容 ---")
    print(section[:300])

    # 清理：先落终态再删
    async with SessionLocal() as session:
        await session.execute(update(Run).where(Run.id == run_id).values(status="cancelled"))
        await session.commit()
    async with SessionLocal() as session:
        await run_service.delete_run(session, run_id)
    print("已清理测试运行")


asyncio.run(main())