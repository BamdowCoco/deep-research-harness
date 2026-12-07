"""端到端抽检：固定 6 个课题各跑一遍，看真实检索下的报告质量与覆盖。

为什么不用单题验收
    一个课题跑通不代表没问题：不同题目命中的来源质量、能否覆盖每个子问题差别很大。
    这里固定一组跨度较大的课题（工具选型、原理、成本、生态），每次改动后跑一遍。

怎么避免和 worker 抢任务
    脚本自己把运行置成 ``running`` 并写一个假 worker_id，worker 只认领 ``queued``，
    所以不会出现「脚本跑一遍、worker 再跑一遍」。

用法：
    uv run python scripts/check_e2e.py            # 跑全部 6 题
    uv run python scripts/check_e2e.py --limit 2  # 只跑前两题
    uv run python scripts/check_e2e.py --set gapfill  # 补搜价值评估 12 题
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import Evidence, Report, Run, RunStatus, RunStep, Source
from app.db.session import SessionLocal
from app.graph.coverage import select_answerable
from app.services.runs import create_run, execute_run
from app.worker.lease import renew


async def _renew_loop(run_id: str, lease_seconds: int) -> None:
    """脚本侧的续租：每 1/3 租约续一次，直到被取消。

    为什么脚本要自己做：worker 有心跳，脚本没有；一次检索可能跑上百秒，
    没续租就会被回收、重复认领（实测留下四个 interrupted 的检索步骤）。

    :param run_id: 运行主键。
    :param lease_seconds: 租约时长。
    """
    interval = max(1.0, lease_seconds / 3)
    while True:
        await asyncio.sleep(interval)
        async with SessionLocal() as session:
            await renew(
                session, run_id=run_id, worker_id="e2e-script", lease_seconds=lease_seconds
            )

TOPICS = [
    # 选型题面：官方文档与定价页都有明确答案，不依赖「同口径实测」
    "近期主流大模型（OpenAI、Anthropic、DeepSeek）的能力与定价档位差异",
    "MCP 协议是什么，它在 Agent 工具调用里解决什么问题",
    "向量数据库的索引类型（HNSW、IVF）工作原理与适用场景",
    # 热点/学术题面：论文与官方博客密集，且时效性强（拆题会带上当天日期）
    "2025 年大模型推理侧优化的主要技术路线（量化、投机解码、KV 缓存）",
    "近两年数学领域的重要进展与开放问题",
    "Web 前端框架当前的选型考量（React、Vue、Svelte）",
]

#: 留出集：**只用于验收，不参与调参**。
#: 每次改动都跑这两套；只看 dev 集就调，很容易把提示词调到只对那几题有效
#: （模式坍塌）。这 6 题刻意选了与 dev 集不同类型的题材，且都**不要**在开发时单独调试。
HOLDOUT = [
    "中国民间剪纸的题材分类与地域风格差异",
    "欧洲中世纪城堡的防御结构与生活条件",
    "睡眠不足对认知功能的实验证据与争议",
    "白酒的香型分类与代表产区",
    "昆虫社会性的演化与分工机制",
    "开源许可证的类型差异与商业使用限制",
]

#: 补搜价值评估集（2026-12-07）：正对照（历史上补搜受益的类型）+ 负对照
#: （历史上补搜零收益的类型）+ 画像多样化覆盖。判定规则与口径见
#: docs/记录/补搜评估方案.md。只用于「补搜去留」评估，不做验收；
#: 刻意避开 HOLDOUT 原题，保持留出集纯净。
GAPFILL_EVAL = [
    # 正对照：学术盘点 / 前端选型 / 民俗文化——历史同类题补搜 +17/+18/+6
    "近两年数学领域的重要进展与开放问题",
    "Web 前端框架当前的选型考量（React、Vue、Svelte）",
    "潍坊风筝非物质文化遗产的传承现状与当代转化",
    "中国木版年画的题材分类与地域风格差异",
    # 负对照：方法学学术题（补搜救不回）与首轮应自足的行业影响题
    "城市地铁网络扩张对通勤时间与沿线房价的影响",
    "正念冥想干预注意力的实验证据与争议",
    "大模型对互联网广告行业竞争格局的影响",
    # 画像多样化：选型比价 / 规范梳理 / 政策解读 / 盘点清单 / 观念史
    "Qdrant 与 Milvus 在百万级向量检索下的选型取舍",
    "MCP 协议的消息结构与版本演进",
    "欧盟人工智能法案分级监管条文要点与生效时间",
    "2025 年中国网络流行语盘点",
    "「天人合一」观念从先秦到宋明理学的演变",
]

OUT_DIR = Path(__file__).resolve().parent.parent / "evals" / "results"


async def run_one(topic: str, plan_override: list[dict] | None = None) -> dict:
    """跑一个课题，返回统计。

    :param topic: 研究课题。
    :param plan_override: 回放模式：直接复用给定拆题结果，不调模型拆题。
        拆题是随机的，同一课题每次题目都不同，因此「冻结拆题」是做检索/取证
        类 A/B 的前提——否则覆盖变化分不清是改动效果还是换了题。
    """
    async with SessionLocal() as session:
        run = await create_run(session, topic=topic)
        run_id = run.id
        # 抢在 worker 前面：置 running + 假 worker_id，避免它被再次认领
        run.status = RunStatus.RUNNING
        run.worker_id = "e2e-script"
        await session.commit()

    async with SessionLocal() as session:
        run = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one()
        # 脚本没有 worker 的心跳，跑长任务（检索 + 取正文可到 100 秒）会被当成过期回收。
        # 这里自己起一个续租任务，跑完取消——否则一次抽检会跑出四五个 interrupted 步骤。
        lease_seconds = get_settings().worker_lease_seconds
        heartbeat = asyncio.create_task(_renew_loop(run_id, lease_seconds))
        try:
            want = await execute_run(session, run, replay_plan=plan_override)
        finally:
            heartbeat.cancel()

    async with SessionLocal() as session:
        stored = await session.get(Run, run_id)
        report = (
            await session.execute(select(Report).where(Report.run_id == run_id))
        ).scalar_one_or_none()
        sources = (
            await session.execute(select(Source).where(Source.run_id == run_id))
        ).scalars().all()
        evidence = (
            await session.execute(select(Evidence).where(Evidence.run_id == run_id))
        ).scalars().all()

    domains = sorted({source.domain for source in sources})
    # 覆盖口径与报告正文一致：≥2 条证据且最高相关度 ≥0.18 才算答上
    # （直接调 writer 同款的 select_answerable）。旧口径按「有 ≥1 条证据」计数，
    # 会把「有证据但没写进正文」的题算成覆盖——指标不能比报告乐观。
    ev_stats: dict[str, tuple[int, float]] = {}
    for item in evidence:
        if not item.question:
            continue
        count, best = ev_stats.get(item.question, (0, 0.0))
        ev_stats[item.question] = (count + 1, max(best, float(item.relevance or 0.0)))
    answered, _dropped = select_answerable(sorted(ev_stats), ev_stats)
    covered = len(answered)
    # 补搜收益：这是用户特别关注的指标——补搜是否真启用、补进来多少条有效证据。
    async with SessionLocal() as session:
        steps = (
            await session.execute(
                select(RunStep).where(
                    RunStep.run_id == run_id,
                    RunStep.node.in_(["evidence_judge", "search"]),
                )
            )
        ).scalars().all()
    ev_step = next((s for s in steps if s.node == "evidence_judge"), None)
    search_step = next((s for s in steps if s.node == "search"), None)
    ev_out = (ev_step.output or {}) if ev_step else {}
    search_out = (search_step.output or {}) if search_step else {}
    supplemented = int(ev_out.get("supplemented", 0) or 0)
    supplement_evidence = int(ev_out.get("new_evidence", 0) or 0)
    # 补搜救活的题数：首轮 <2 条、补搜后 ≥2 条。聚合的 new_evidence 分不清
    # 「救活」与「锦上添花」，这个数才是补搜去留评估的核心指标。
    first_round = {str(k): int(v) for k, v in (ev_out.get("first_round_evidence") or {}).items()}
    added_by_q = {str(k): int(v) for k, v in (ev_out.get("per_question_added") or {}).items()}
    rescued = sum(
        1
        for q, before in first_round.items()
        if before < 2 and before + int(added_by_q.get(q, 0)) >= 2
    )
    # 检索阶段耗时与准入丢弃率：判断「检索策略被改坏」比看报告更快。
    hits = int(search_out.get("hits", 0) or 0)
    dropped_total = sum((search_out.get("dropped") or {}).values())
    dropped_rate = round(dropped_total / hits, 3) if hits else 0.0

    return {
        "topic": topic,
        "run_id": run_id,
        "status": stored.status if stored else "?",
        "questions": want.get("questions", 0),
        "sources": len(sources),
        "domains": domains,
        "evidence": len(evidence),
        "covered_questions": covered,
        "evidenced_questions": len(ev_stats),
        "citations": len((report.citations or []) if report else []),
        "verified_ratio": report.verified_ratio if report else 0.0,
        "chars": len(report.markdown) if report else 0,
        # 补搜：是否启用 / 补进的有效证据数 / 模型写词数 / 救活的题数
        "supplemented": supplemented,
        "supplement_evidence": supplement_evidence,
        "model_queries": int(ev_out.get("model_queries", 0) or 0),
        "rescued_by_supplement": rescued,
        "search_ms": int((search_step.latency_ms or 0) if search_step else 0),
        "dropped_rate": dropped_rate,
    }


async def replay_once(source_run_id: str) -> None:
    """用某个历史运行的拆题结果重跑一遍（不重新拆题）。

    :param source_run_id: 提供 planner 输出的运行 ID。
    """
    async with SessionLocal() as session:
        source = (await session.execute(select(Run).where(Run.id == source_run_id))).scalar_one()
        step = (
            await session.execute(
                select(RunStep).where(
                    RunStep.run_id == source_run_id, RunStep.node == "planner"
                )
            )
        ).scalar_one_or_none()
    output = (step.output or {}) if step else {}
    questions = [str(q) for q in output.get("questions") or []]
    per_question = [list(qs) for qs in output.get("question_queries") or []]
    flattened = [str(q) for q in output.get("queries") or []]
    if not per_question and questions:
        size = max(1, len(flattened) // max(1, len(questions)))
        per_question = [flattened[i * size:(i + 1) * size] for i in range(len(questions))]
    plan = [
        {"question": question, "queries": per_question[i] if i < len(per_question) else []}
        for i, question in enumerate(questions)
    ]
    if not plan:
        print(f"该运行没有可复用的拆题输出：{source_run_id}")
        return
    print(f"回放 {source_run_id} 的拆题：{len(plan)} 题")
    for index, item in enumerate(plan, 1):
        print(f"  Q{index}: {item['question'][:50]}")

    row = await run_one(source.topic, plan)
    print(
        f"  状态 {row['status']} | 证据 {row['evidence']} | 覆盖 "
        f"{row['covered_questions']}/{row['questions']} | 补搜 {row['supplemented']} 次 "
        f"+{row['supplement_evidence']} | 检索 {row['search_ms'] / 1000:.0f}s"
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"replay-{source_run_id[:8]}-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(
        json.dumps({"source": source_run_id, "rows": [row]}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"已写入 {path}")


async def main() -> None:
    parser = argparse.ArgumentParser(description="端到端抽检")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--set",
        choices=["dev", "holdout", "both", "gapfill"],
        default="dev",
        help="dev=调参用的固定集；holdout=只看不调参的留出集；both=两套都跑；"
        "gapfill=补搜价值评估 12 题（见 docs/记录/补搜评估方案.md）",
    )
    parser.add_argument(
        "--replay-plan",
        default="",
        metavar="RUN_ID",
        help="回放模式：复用该运行的拆题结果，只跑检索→取证→写作。"
        "拆题随机，冻结它才能干净地 A/B 检索类改动。",
    )
    args = parser.parse_args()

    if args.replay_plan:
        await replay_once(args.replay_plan)
        return
    if args.set == "dev":
        chosen = TOPICS
    elif args.set == "holdout":
        chosen = HOLDOUT
    elif args.set == "gapfill":
        chosen = GAPFILL_EVAL
    else:
        chosen = TOPICS + HOLDOUT
    topics = chosen[: args.limit] if args.limit else chosen

    rows = []
    for index, topic in enumerate(topics, 1):
        print(f"\n[{index}/{len(topics)}] {topic}")
        try:
            row = await run_one(topic)
        except Exception as exc:  # noqa: BLE001 - 一题失败不该废掉整批
            # 上一版没有这层保护：任何一题抛异常，整轮抽检直接退出、结果文件也不写，
            # 等于白跑 20 分钟。失败也要留一行，便于单独重跑。
            print(f"  失败：{type(exc).__name__}: {exc}")
            rows.append(
                {
                    "topic": topic,
                    "run_id": "",
                    "status": "error",
                    "questions": 0,
                    "sources": 0,
                    "domains": [],
                    "evidence": 0,
                    "covered_questions": 0,
                    "citations": 0,
                    "verified_ratio": 0.0,
                    "chars": 0,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        rows.append(row)
        print(
            f"  状态 {row['status']} | 来源 {row['sources']}（域名 {len(row['domains'])}）"
            f" | 证据 {row['evidence']} | 覆盖 {row['covered_questions']}/{row['questions']}"
            f" | 引用 {row['citations']} | 可核查 {row['verified_ratio']:.2f} | {row['chars']} 字"
            f" | 补搜 {row['supplemented']} 次 → +{row['supplement_evidence']}"
            f"（模型写词 {row['model_queries']}，救活 {row['rescued_by_supplement']} 题）"
        )
        print(f"  域名: {', '.join(row['domains'][:8])}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"e2e-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(
        json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"), "rows": rows},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n结果写入 {path}")

    empty = [row for row in rows if row["sources"] == 0]
    if empty:
        print(f"⚠️ 有 {len(empty)} 题一条来源都没搜到，检查检索源是否可用")


if __name__ == "__main__":
    asyncio.run(main())
