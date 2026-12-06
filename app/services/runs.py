"""运行用例：创建、执行、查询。

W1 只做到「课题 → 子问题 → 来源列表」；报告、证据判定与引用校验在 W2。
执行是同步的（便于演示与测试），W2 换 worker + 租约时 API 契约不变。
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger
from app.db.models import Evidence, Report, Run, RunStatus, RunStep, Source
from app.graph.budget import BudgetExceeded, LlmUsage, RunCancelled, check_cancelled, llm_cost_cents
from app.graph.budget import check as check_budget
from app.graph.evidence_judge import judge_sentences
from app.graph.planner import plan_questions
from app.graph.profile_agent import generate_profile
from app.graph.profiles import brief, keyword_profile, profile_from_output
from app.graph.queries import (
    coverage,
    is_foreign_page,
    is_industry_topic,
    is_pricing_question,
    page_is_relevant,
    reject_reason,
)
from app.tools.benchmarks import curated_hits
from app.tools.crawl import deep_links
from app.tools.fetch import fetch_html, fetch_texts
from app.tools.scholar import fetch_markdown, is_english_query, search_arxiv, search_github
from app.tools.search import get_search_provider

logger = get_logger(__name__)

#: 每次运行最多抓几篇正文。官方文档优先，扩到 10 篇以提高证据密度。
#: 抓取上限：抓取是证据的唯一来源，10 页对 20+ 条查询明显不够（实测只抓到 7/11 页）。
#: 按查询数放大，并设硬上限控制耗时。
#: 整批抓取的墙钟上限：慢站点只会让自己缺席，不能拖死整个节点。
#: 重排候选上限：150 条一次交给模型要 304 秒，而 60 条之后进不了抓取名额。
_RERANK_MAX_CANDIDATES = 60
_FETCH_BUDGET_SECONDS = 90.0
_FETCH_LIMIT = 10
_FETCH_LIMIT_MAX = 30

_TERMINAL_STATUSES = {
    RunStatus.COMPLETED,
    RunStatus.FAILED,
    RunStatus.CANCELLED,
    RunStatus.BUDGET_EXHAUSTED,
}


async def create_run(
    session: AsyncSession,
    *,
    topic: str,
    max_steps: int | None = None,
    max_tokens: int | None = None,
    max_cost_cents: int | None = None,
    allow_code: bool = False,
    auto_title: bool = True,
) -> Run:
    """创建一次运行（排队态），预算取默认值或调用方指定值。

    :raises AppError: 既没配模型、也没开调试模式时抛 ``LLM_NOT_CONFIGURED``——
        没有 key 时拆题会静默回退规则版，跑出来的东西看着正常却「不是用户以为的」，
        所以这里宁可明确拒绝。
    """
    settings = get_settings()
    from app.services.settings import get_row, is_llm_ready

    row = await get_row(session)
    if not row.debug_mode and not is_llm_ready(row):
        raise AppError(
            ErrorCode.LLM_NOT_CONFIGURED,
            "尚未配置模型 API：请到设置页填写并测试连接，或打开临时调试模式",
            status_code=409,
            detail={"hint": "/settings"},
        )
    run = Run(
        topic=topic.strip(),
        status=RunStatus.QUEUED,
        allow_code=allow_code,
            auto_title=auto_title,
        budget_max_steps=max_steps or settings.budget_max_steps,
        budget_max_tokens=max_tokens or settings.budget_max_tokens,
        budget_max_cost_cents=max_cost_cents or settings.budget_max_cost_cents,
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)
    return run


_ACTIVE_STATUSES = {
    RunStatus.QUEUED,
    RunStatus.PLANNING,
    RunStatus.RUNNING,
    RunStatus.WAITING_APPROVAL,
}
_DONE_STATUSES = {
    RunStatus.COMPLETED,
    RunStatus.FAILED,
    RunStatus.CANCELLED,
    RunStatus.BUDGET_EXHAUSTED,
}


async def list_runs_page(
    session: AsyncSession,
    *,
    limit: int = 20,
    offset: int = 0,
    scope: str = "all",
) -> tuple[list[Run], int]:
    """按创建时间倒序分页返回运行。

    排序用自增的 ``seq_no``：``created_at`` 只到秒，批量建的会撞在同一秒，
    再按随机 UUID 兜底就会让翻页重复或漏行。

    :param session: 数据库会话。
    :param limit: 每页条数。
    :param offset: 跳过条数。
    :param scope: ``all`` / ``active``（未结束）/ ``done``（已结束）。
    :return: ``(本页运行, 过滤后的总数)``。
    """
    from sqlalchemy import func

    stmt = select(Run)
    count_stmt = select(func.count()).select_from(Run)
    if scope == "active":
        stmt = stmt.where(Run.status.in_(_ACTIVE_STATUSES))
        count_stmt = count_stmt.where(Run.status.in_(_ACTIVE_STATUSES))
    elif scope == "done":
        stmt = stmt.where(Run.status.in_(_DONE_STATUSES))
        count_stmt = count_stmt.where(Run.status.in_(_DONE_STATUSES))

    total = int((await session.execute(count_stmt)).scalar_one())
    page = stmt.order_by(Run.seq_no.desc()).offset(offset).limit(limit)
    return list((await session.execute(page)).scalars().all()), total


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


async def _existing_dedup_keys(session: AsyncSession, run_id: str) -> set[str]:
    """取本次运行已有的证据指纹，用于续跑与补检索时去重。"""
    rows = (
        await session.execute(select(Evidence.dedup_key).where(Evidence.run_id == run_id))
    ).scalars().all()
    return {key for key in rows if key}


async def _extract_for_question(
    session: AsyncSession,
    run: Run,
    question: str,
    sources: list[Source],
    seen: set[str],
) -> int:
    """从给定来源里为某一个问题抽句，返回新增条数。"""
    from app.graph.evidence import dedup_key, extract_quotes

    added = 0
    for source in sources:
        for quote, score in extract_quotes(
            source.text or "", question, limit=2, min_score=0.12
        ):
            key = dedup_key(quote)
            if key in seen:
                continue
            seen.add(key)
            session.add(
                Evidence(
                    run_id=run.id,
                    source_id=source.id,
                    quote=quote,
                    question=question[:300],
                    verdict="support" if score >= 0.12 else "neutral",
                    relevance=score,
                    dedup_key=key,
                )
            )
            added += 1
    return added


async def _judge_evidence(
    session: AsyncSession,
    run: Run,
    questions: list[str],
    llm: tuple[str, str, str] | None = None,
    step: Any = None,
) -> tuple[int, int, dict[str, int]]:
    """按子问题抽可引用句，落 ``evidence``。

    两步：规则先粗筛出候选句（字面重合，宁多勿漏），再让模型逐句判定
    「这句能不能回答这个问题」。第二步是关键——字面重合挑不出「答得了问题」，
    问定价抽到「支持多模态」这种句子，正是证据长期不合格的主因。

    不能把所有问题拼成一个串去筛：拼接后查询串的二元组几百个，单句重合率被摊薄
    到接近 0，留下的全是「碰巧有几个字相同」的句子。

    :param session: 数据库会话。
    :param run: 当前运行。
    :param questions: 子问题，逐条作为筛选取证的单位。
    :param llm: 模型配置；``None`` 时只走规则粗筛（调试模式或测试）。
    :param step: 当前步骤，用于记录模型用量。
    :return: ``(证据条数, 每个问题的证据条数)``。
    """
    from app.graph.evidence import dedup_key, extract_quotes

    sources = await get_run_sources(session, run.id)
    seen = await _existing_dedup_keys(session, run.id)
    count = 0
    per_question: dict[str, int] = {}

    # 第一阶段：为每个问题收集候选句并并发判定。
    # 之前是「逐题串行」：5 个问题 × 每次 40–60 秒，单节点 300 秒都跑不完，
    # 直接被租约回收、反复重跑（实测同题连跑 5 次、最长 305 秒）。
    plans: list[tuple[str, list[tuple[Source, str, float]]]] = []
    #: 每题诊断：候选数 vs 最终保留数，用来区分「没搜到」与「搜到了但答不了」
    diagnose: dict[str, dict[str, int]] = {}
    for question in questions:
        await check_cancelled(session, run)
        if llm is None:
            plans.append((question, []))
            continue
        candidates: list[tuple[Source, str, float]] = []
        for source in sources:
            for quote, score in extract_quotes(
                source.text or "", question, limit=_EVIDENCE_PER_SOURCE, min_score=0.10
            ):
                if dedup_key(quote) not in seen:
                    candidates.append((source, quote, score))
        candidates.sort(key=lambda item: -item[2])
        budgeted = _candidate_budget(candidates)
        diagnose.setdefault(question, {})["candidates"] = len(budgeted)
        plans.append((question, budgeted))

    gate = asyncio.Semaphore(_JUDGE_CONCURRENCY)
    usages: list[LlmUsage] = []

    async def _judge(question: str, cands: list[tuple[Source, str, float]]):
        """判定单个问题的候选句；并发度由 gate 控制。"""
        if llm is None or not cands:
            return list(range(len(cands))), None
        async with gate:
            judged = await judge_sentences(
                question, [quote for _s, quote, _sc in cands], llm
            )
        if judged is None:
            return list(range(len(cands))), None
        keep, usage = judged
        return keep, usage

    results = await asyncio.gather(*(_judge(q, c) for q, c in plans))
    for (_question, _cands), (_keep, usage) in zip(plans, results, strict=True):
        if usage is not None:
            usages.append(usage)
    if usages and step is not None:
        _bill(run, sum(usages, LlmUsage()), step)

    # 第二阶段：按原顺序写库（共用同一个 session，必须串行）
    for (question, cands), (keep, _usage) in zip(plans, results, strict=True):
        before = len(seen)
        if llm is None:
            await _extract_for_question(session, run, question, sources, seen)
        else:
            for index in keep[:_EVIDENCE_PER_QUESTION]:
                source, quote, score = cands[index]
                key = dedup_key(quote)
                if key in seen:
                    continue
                seen.add(key)
                session.add(
                    Evidence(
                        run_id=run.id,
                        source_id=source.id,
                        quote=quote,
                        question=question[:300],
                        verdict="support" if score >= 0.12 else "neutral",
                        relevance=score,
                        dedup_key=key,
                    )
                )
        per_question[question] = len(seen) - before
        count += per_question[question]
        diagnose.setdefault(question, {})["kept"] = per_question[question]
    return count, per_question, diagnose


#: 某个问题的证据少于这个数，就认为取证不足，值得补搜一次。
#: 正文短于这个字符数，就用 DeepSeek Fetch 兜底重抓。
#: sources.url 是 varchar(512)；超长 URL 多为检索 API 的查询串，直接丢。
_MAX_URL_CHARS = 500
_THIN_PAGE_CHARS = 500
_MAX_PAGE_CHARS = 4000

#: 证据配额：表格类页面一行就是一条事实（价格、规格各一行），掐到 3 条会把
#: 同一个价格表的前三行（模型名、版本、输出长度）留下、把真正要的价格行截掉。
#: 一次「能否回答问题」判定的候选句上限：太多会把单次调用拖到数分钟。
#: 判定并发度：5 个问题串行时单节点能跑到 300 秒，并发 3 路可压到 1/2 以下。
_JUDGE_CONCURRENCY = 3
#: 候选句基数按质量分动态调节：先取「相对最强分 45% 以上」的全部候选，
#: 不足下限就补足，超过上限才截断。固定 24 条会把同一批材料里更好的句子挡在门外，
#: 而 candidate 越多，单题「一条都留不下」的概率越低——这正是整题零证据的主因。
_JUDGE_CANDIDATE_FLOOR = 24
_JUDGE_CANDIDATE_CEIL = 64
_JUDGE_RELATIVE_FLOOR = 0.45
_EVIDENCE_PER_SOURCE = 6
_EVIDENCE_PER_QUESTION = 8


def _candidate_budget(candidates: list[Any]) -> list[Any]:
    """按质量分决定这一题要送多少候选句给模型判定。

    规则：保留相对最强分 45% 以上的候选，下限 24 条、上限 64 条。
    质量普遍高（很多句子都在顶分附近）时就多送，质量参差时自动收缩，
    避免为了一两道题把判定调用拖到几分钟。

    :param candidates: 已按分数降序排列的 ``(source, quote, score)``。
    :return: 本次实际要送判定的候选。
    """
    if not candidates:
        return []
    best = max(float(item[2]) for item in candidates)
    relative = best * _JUDGE_RELATIVE_FLOOR
    kept = [item for item in candidates if float(item[2]) >= relative]
    if len(kept) < _JUDGE_CANDIDATE_FLOOR:
        kept = candidates[:_JUDGE_CANDIDATE_FLOOR]
    return kept[:_JUDGE_CANDIDATE_CEIL]
_GAP_THRESHOLD = 2
#: 每次运行最多补几个问题：再多就变成「无限重搜」，预算和时长都失控。
_GAP_MAX_QUESTIONS = 3
#: 每个缺口问题最多补几轮：第一轮换「官方文档 / 定价」，第二轮再换「基准 / 对比 / 教程」。
#: 每个缺口问题只补一轮：实测第二轮基本是在换同义词，收益远低于第一轮
#: （6 次补搜 = 3 缺口 × 2 轮，第二轮贡献常年为 0）。
_GAP_ROUNDS = 1


async def _supplement_gaps(
    session: AsyncSession,
    run: Run,
    questions: list[str],
    queries: list[str],
    per_question: dict[str, int],
    llm: tuple[str, str, str] | None = None,
    diagnose: dict[str, dict[str, int]] | None = None,
) -> dict[str, Any]:
    """证据不足的问题，换一组检索词再搜一轮。

    只补「判定全否」的题（有候选、但模型认为都答不了）：那才是「换资料类型」能救的缺口。
    ``候选=0`` 说明检索阶段就没带回相关页面，再搜两轮多半同方向，属于白花钱。

    :param session: 数据库会话。
    :param run: 当前运行。
    :param questions: 问题原句。
    :param queries: 与 ``questions`` 对齐的检索词。
    :param per_question: 首轮取证后每个问题的证据条数。
    :param llm: 模型配置；``None`` 时退回固定模板换词。
    :param diagnose: 证据判定留下的「候选数/保留数」，用来区分缺口类型。
    :return: 补搜统计，写进步骤 output。
    """
    from app.services.settings import get_row

    def _judged_all_out(question: str) -> bool:
        """该题是不是「有候选但一条都没留下」。"""
        info = (diagnose or {}).get(question) or {}
        candidates = int(info.get("candidates", 0) or 0)
        kept = int(info.get("kept", 0) or 0)
        return candidates > 0 and kept == 0

    gaps = [
        q
        for q in questions
        if per_question.get(q, 0) < _GAP_THRESHOLD and (diagnose is None or _judged_all_out(q))
    ]
    stats: dict[str, Any] = {
        "gap_questions": len(gaps),
        "supplemented": 0,
        "new_sources": 0,
        "new_evidence": 0,
    }
    if not gaps:
        return stats

    row = await get_row(session)
    search_name = "mock" if row.debug_mode else (row.search_provider or None)
    provider = get_search_provider(search_name, api_key=row.search_api_key or row.llm_api_key)
    existing_urls = {s.url for s in await get_run_sources(session, run.id)}
    seen = await _existing_dedup_keys(session, run.id)
    index_of = {question: index for index, question in enumerate(questions)}

    for round_index in range(_GAP_ROUNDS):
      for question in gaps[:_GAP_MAX_QUESTIONS]:
          try:
              await check_budget(session, run)
          except (BudgetExceeded, RunCancelled):
              break

          base = queries[index_of.get(question, 0)] if queries else question
          # 第一轮优先让模型按「缺什么」现场写检索词（带本画像的资料类型），
          # 失败或模型不可用才退回固定模板——原模板只会追加 official/benchmark，
          # 对历史、盘点、观念类课题方向是错的。
          variants_rounds = [
              [question, f"{base} official documentation", f"{base} pricing docs"],
              [f"{base} benchmark", f"{base} comparison", f"{base} 教程 对比"],
          ]
          if round_index == 0 and llm is not None:
              from app.graph.gap_queries import gap_queries

              profile_out = await _step_output(session, run.id, "profile") or {}
              made = await gap_queries(
                  topic=run.topic,
                  question=question,
                  count=per_question.get(question, 0),
                  source_types=[str(item) for item in profile_out.get("source_types") or []],
                  domains=[_domain_of(url) for url in list(existing_urls)[:12]],
                  llm=llm,
              )
              if made is not None:
                  model_queries, gap_usage = made
                  _bill(run, gap_usage, None)
                  stats["model_queries"] = int(stats.get("model_queries", 0)) + len(model_queries)
                  # 落库：只看计数没法判断「补搜无效是词写得差，还是根本没有这类资料」。
                  # 记下每题实际发出的检索词，回归时能直接比对。
                  stats.setdefault("model_query_list", []).append(
                      {"question": question[:60], "queries": model_queries}
                  )
                  variants_rounds[0] = model_queries or variants_rounds[0]
          fresh: list[Any] = []
          for candidate in variants_rounds[round_index]:
              try:
                  hits = await provider.search(candidate, limit=5)
              except Exception as exc:  # noqa: BLE001 - 单次补搜失败不该中断运行
                  logger.info(
                      "evidence.gap_search_failed",
                      extra={"run_id": run.id, "error": str(exc)},
                  )
                  continue
              fresh = [
                  hit
                  for hit in hits
                  if hit.url not in existing_urls
                  and len(hit.url or "") <= _MAX_URL_CHARS
                  and reject_reason(
                      hit.url, hit.title, hit.snippet, candidate, score=hit.score
                  )
                  is None
              ][:3]
              # 同一条检索可能返回重复 URL：先按 URL 去重再入库，
              # 否则 (run_id,url) 唯一键会抛 IntegrityError、整条运行回滚。
              seen_round: set[str] = set()
              fresh = [h for h in fresh if not (h.url in seen_round or seen_round.add(h.url))]
              if fresh:
                  break

          if fresh:
              texts = await fetch_texts([hit.url for hit in fresh])
              new_sources: list[Source] = []
              for hit in fresh:
                  existing_urls.add(hit.url)
                  # 抓到正文再核一次：摘要像回事、正文却和检索词无关的页面不要
                  body = texts.get(hit.url) or ""
                  if body and not _looks_relevant(f"{hit.title} {body[:800]}", candidate):
                      stats["rejected"] = int(stats.get("rejected", 0)) + 1
                      continue
                  source = Source(
                      run_id=run.id,
                      url=hit.url,
                      title=_clip(hit.title, 255),
                      domain=_clip(hit.domain, 255),
                      text=texts.get(hit.url) or "",
                  )
                  session.add(source)
                  new_sources.append(source)
              await session.flush()
              stats["new_sources"] += len(new_sources)
              stats["supplemented"] += 1
              stats["new_evidence"] += await _extract_for_question(
                  session, run, question, new_sources, seen
              )
              continue

          # 没有新 URL，但既有来源里可能只存了摘要：补抓正文后重新抽句
          all_sources = await get_run_sources(session, run.id)
          thin = [src for src in all_sources if len(src.text or "") < 200][:3]
          if not thin:
              continue
          refetched = await fetch_texts([src.url for src in thin])
          improved = [
                src
                for src in thin
                if len(refetched.get(src.url) or "") > len(src.text or "")
            ]
          for src in improved:
              src.text = refetched[src.url]
          if improved:
              await session.flush()
              stats["refetched"] = int(stats.get("refetched", 0)) + len(improved)
              stats["supplemented"] += 1
              stats["new_evidence"] += await _extract_for_question(
                  session, run, question, improved, seen
              )

    await session.commit()
    return stats


async def _profile_brief(session: AsyncSession, run_id: str) -> str:
    """取本次运行的研究画像说明（拆题阶段算好并写进步骤输出）。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :return: 画像说明；没有则返回空串（写作退回通用模板）。
    """
    planner_out = await _step_output(session, run_id, "planner") or {}
    return str(planner_out.get("profile_brief") or "")


async def _write_report(
    session: AsyncSession,
    run: Run,
    questions: list[str],
    llm: tuple[str, str, str] | None,
    *,
    title: str = "",
) -> tuple[Report, list[dict[str, Any]], dict[int, str]]:
    """生成报告并落库（可核查率先置 0，由 verifier 回填）。

    有模型时让模型按「研究问题」逐条作答、用给定编号引用；没有模型或调用失败时
    退回规则版 ``build_report()``。两条路的产物结构一致，verifier 不需要区分。

    :param session: 数据库会话。
    :param run: 当前运行。
    :param questions: 子问题。
    :param llm: 模型配置；``None`` 表示不调模型。
    :param title: 拆题时收窄过的课题名；为空时沿用用户输入的课题。
    :return: ``(report, citations, source_id -> 原文)``。
    """
    from app.graph.report import build_report
    from app.graph.writer import (
        balance_bold,
        llm_write_report,
        prune_unbacked_conclusion,
        renumber_citations,
        strip_citation_column,
        strip_placeholder_rows,
    )

    # 报告标题用收窄后的题名：读者要的是「这份研究在答什么」，不是复述一句粗糙输入
    topic = title or run.topic

    rows = (
        await session.execute(
            select(Evidence, Source)
            .join(Source, Evidence.source_id == Source.id)
            .where(Evidence.run_id == run.id)
            .order_by(Evidence.relevance.desc())
        )
    ).all()

    # 先按证据量裁剪问题：一个问不到东西的问题，写进报告只会得到一句「资料不足」，
    # 读者读到的是废话。证据不足的问题不进正文，只在结尾说明「哪一问没答」。
    stats: dict[str, tuple[int, float]] = {}
    for evidence, _source in rows:
        key = evidence.question or ""
        count, best = stats.get(key, (0, 0.0))
        stats[key] = (count + 1, max(best, evidence.relevance))
    from app.graph.coverage import select_answerable

    kept_questions, dropped_questions = select_answerable(questions, stats)

    # 按子问题分组编号：模型看到的是「这一条属于哪一问」，读者也能对得上
    order = {question: index for index, question in enumerate(kept_questions)}
    ordered = sorted(
        rows,
        key=lambda pair: (order.get(pair[0].question or "", len(order)), -pair[0].relevance),
    )
    evidences = [
        {
            "n": index + 1,
            "quote": evidence.quote,
            "url": source.url,
            "title": source.title,
            "source_id": source.id,
            "relevance": evidence.relevance,
            "question": evidence.question,
        }
        for index, (evidence, source) in enumerate(ordered)
    ]

    markdown = ""
    citations: list[dict[str, Any]] = []
    writer_usage = LlmUsage()
    if llm is not None and evidences:
        written = await llm_write_report(
            topic=topic,
            questions=kept_questions,
            evidences=evidences,
            llm=llm,
            profile_brief=await _profile_brief(session, run.id),
        )
        if written is not None:
            markdown, used, writer_usage = written
            # 只保留正文真正引用到的证据；重排成 1..k，正文里的编号同步改
            valid = {item["n"] for item in evidences if item["n"] in used}
            if valid:
                markdown, mapping = renumber_citations(markdown, valid)
                by_old = {item["n"]: item for item in evidences}
                citations = [
                    {
                        "n": new_n,
                        "quote": by_old[old_n]["quote"],
                        "url": by_old[old_n]["url"],
                        "title": by_old[old_n]["title"],
                        "source_id": by_old[old_n]["source_id"],
                    }
                    for old_n, new_n in sorted(mapping.items(), key=lambda pair: pair[1])
                ]
            else:
                markdown = ""

    if not markdown:
        markdown, citations = build_report(
            topic=topic, questions=kept_questions or questions, evidences=evidences
        )

    # 表格里的「资料未说明」行：读者要的是数据，不是占位符
    markdown = strip_placeholder_rows(markdown)
    # 表格里不要「依据/来源」列：引用写在表格前后，列只放事实
    markdown = strip_citation_column(markdown)
    # 结论里提到、正文却没展开的型号，整句删掉——无出处的推荐比少一句更糟
    markdown = prune_unbacked_conclusion(markdown)
    # 删句可能把粗体的一半删掉，落单的 ** 会字面显示出来
    markdown = balance_bold(markdown)

    # 被裁掉的问题要明说：读者需要知道「这份报告没答哪一问」，而不是以为报告只答了这些。
    # 措辞按「研究限制」写，不写「本报告覆盖 x/y」——那是流水线的统计，
    # 读者要的是「这部分没查到可靠资料」，别把内部指标混进正文。
    if dropped_questions and markdown:
        notes = ["", "## 未覆盖的问题", ""]
        notes.append("以下问题没有找到足以支撑结论的公开资料，因此不写入正文：")
        notes.extend(f"- {question}" for question in dropped_questions)
        markdown = markdown.rstrip() + "\n" + "\n".join(notes) + "\n"

    # 报告产物自带标题：导出的 markdown 与页面共用同一份内容，标题不该只存在于页面外壳
    if not markdown.lstrip().startswith("# "):
        markdown = f"# {topic}\n\n" + markdown.lstrip()

    report = Report(run_id=run.id, markdown=markdown, citations=citations, verified_ratio=0.0)
    session.add(report)
    await session.commit()
    await session.refresh(report)

    texts = {source.id: (source.text or "") for _, source in rows}
    return report, citations, texts, writer_usage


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


def _refresh_cost(run: Run) -> int:
    """按累计的输入/输出/缓存命中 token 重算费用。

    每次模型调用各自取整会把尾差累加成偏差；统一从累计数重算，分数只与总量有关。
    触发时机是「每拿到一次响应就调一次」，所以界面上看到的是实时增长，而不是跑完
    才一次性算出来的结果。

    :param run: 当前运行（就地更新 ``used_cost_cents``）。
    :return: 新的费用（分）。
    """
    run.used_cost_cents = llm_cost_cents(
        run.used_prompt_tokens,
        run.used_completion_tokens,
        cache_hit_tokens=run.used_cache_hit_tokens,
    )
    return run.used_cost_cents


def _bill(run: Run, usage: LlmUsage, step: RunStep | None = None) -> int:
    """把一次模型响应的用量记到账上，并把这一笔的金额写到对应步骤。

    记账来源是响应体里的 ``usage``，不是对提示词长度的估算，所以金额能对上厂商账单。
    运行级金额始终由累计 token 重算（权威值）；步骤级金额是这一笔自己的价格，
    两者相差的零头来自「各自向上取整」，界面上以运行级为准。

    :param run: 当前运行。
    :param usage: 这一次响应的用量。
    :param step: 对应的步骤行；``None`` 表示不落步骤级金额。
    :return: 累计后的运行金额（分）。
    """
    run.used_tokens += usage.total
    run.used_prompt_tokens += usage.prompt
    run.used_completion_tokens += usage.completion
    run.used_cache_hit_tokens += usage.cache_hit
    cost = _refresh_cost(run)
    if step is not None:
        step.tokens = usage.total
        step.cost_cents = usage.cost_cents()
    return cost


async def _next_seq(session: AsyncSession, run_id: str) -> int:
    """返回下一个可用的步骤序号。

    直接取库里最大值 +1，而不是用内存里的计数：运行可能从挂起态恢复、也可能
    被另一个进程推进过，内存值不一定等于库里的真相。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :return: 可安全插入的 ``seq``。
    """
    from sqlalchemy import func

    current = (
        await session.execute(select(func.max(RunStep.seq)).where(RunStep.run_id == run_id))
    ).scalar()
    return (current or 0) + 1


async def _has_report(session: AsyncSession, run_id: str) -> bool:
    """该运行是否已经有报告落库（决定终态是不是「有产出的降级」）。"""
    from sqlalchemy import func

    count = (
        await session.execute(
            select(func.count()).select_from(Report).where(Report.run_id == run_id)
        )
    ).scalar_one()
    return count > 0


async def _terminate(
    session: AsyncSession,
    run: Run,
    *,
    status: str,
    node: str,
    detail: dict[str, Any],
    error: str | None = None,
) -> None:
    """把运行落到终态，并补一条说明「为什么停」的步骤。

    :param session: 数据库会话。
    :param run: 当前运行。
    :param status: 终态，``cancelled`` 或 ``budget_exhausted``。
    :param node: 步骤节点名，便于前端按节点着色。
    :param detail: 落进步骤 ``output`` 的结构化原因。
    :param error: 写进 ``runs.error`` 的短说明；取消不算错误，传 ``None``。
    """
    seq = await _next_seq(session, run.id)
    session.add(
        RunStep(run_id=run.id, seq=seq, node=node, status=status, output=detail)
    )
    run.used_steps = seq
    run.status = status
    run.finished_at = datetime.now()
    run.error = error
    # 收尾时扫一遍：运行已经停了，任何还挂 running 的步骤都要落成 interrupted，
    # 否则界面上会出现「任务已完成、但第 5 步仍在运行」的僵尸行（重复认领时会重跑节点）。
    await _mark_interrupted(session, run.id)
    await session.commit()


def _summary(run: Run, questions: list[str], sources: int, started: float) -> dict[str, Any]:
    """拼出 ``execute_run`` 的统一返回结构，正常与提前结束共用。"""
    return {
        "run_id": run.id,
        "status": run.status,
        "questions": len(questions),
        "sources": sources,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


async def _step_output(
    session: AsyncSession, run_id: str, node: str
) -> dict[str, Any] | None:
    """取某节点最近一次成功步骤的输出；没有则 ``None``。

    续跑靠它判断「这一步做完了没有」：步骤里记的输出就是重跑时要复用的输入，
    不需要另建一张「进度表」。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :param node: 节点名。
    :return: 步骤 ``output``；该节点没有成功记录时为 ``None``。
    """
    step = (
        await session.execute(
            select(RunStep)
            .where(RunStep.run_id == run_id, RunStep.node == node, RunStep.status == "ok")
            .order_by(RunStep.seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return step.output if step else None


async def _sources_count(session: AsyncSession, run_id: str) -> int:
    """该运行已落库的来源条数（去重后）。"""
    from sqlalchemy import func

    return int(
        (
            await session.execute(
                select(func.count()).select_from(Source).where(Source.run_id == run_id)
            )
        ).scalar_one()
    )


async def _has_pending_approval(session: AsyncSession, run_id: str) -> bool:
    """该运行是否还有待处理的人工审批。

    续跑时不重复发起审批：否则同一个中断会被写两条待办，人工批一条、另一条永远挂着。
    """
    from sqlalchemy import func

    from app.db.models import Approval

    count = (
        await session.execute(
            select(func.count())
            .select_from(Approval)
            .where(Approval.run_id == run_id, Approval.status == "pending")
        )
    ).scalar_one()
    return int(count) > 0


async def _start_step(session: AsyncSession, run: Run, node: str) -> RunStep:
    """先落一条 ``running`` 步骤，让界面立刻看到「这一步在做」。

    以前只在节点结束时写步骤，长节点（检索、抓取、写作）执行期间界面没有任何变化，
    用户会以为卡住。先写 running、结束再改成 ok，代价只是一次 UPDATE。

    :param session: 数据库会话。
    :param run: 当前运行。
    :param node: 节点名。
    :return: 已提交的步骤对象。
    """
    seq = await _next_seq(session, run.id)
    step = RunStep(run_id=run.id, seq=seq, node=node, status="running", output=None)
    session.add(step)
    run.used_steps = seq
    # 记下这一刻的累计 token：_finish_step 用它反推「本步自己用了多少」，
    # 这样不调模型的节点（检索、校验）也能显示出真实消耗，而不是永远 0。
    run._tokens_at_step_start = run.used_tokens
    await session.commit()
    await session.refresh(step)
    return step


async def _finish_step(
    session: AsyncSession,
    step: RunStep,
    *,
    output: dict[str, Any] | None = None,
    latency_ms: int | None = None,
    status: str = "ok",
    run: Run | None = None,
) -> None:
    """把 running 步骤收尾成终态。

    :param session: 数据库会话。
    :param step: 步骤行。
    :param output: 写进 ``output`` 的结构化结果。
    :param latency_ms: 耗时；不传时按 ``created_at`` 到现在补算。
    :param status: 终态。
    :param run: 当前运行；传入时把「本步期间消耗的 token」补齐到 ``step.tokens``，
        保证每个节点都有 token 用量，而不是只有调模型的节点有。
    """
    step.status = status
    step.output = output
    if latency_ms is None and step.created_at:
        step.latency_ms = max(
            0, int((datetime.now() - step.created_at).total_seconds() * 1000)
        )
    else:
        step.latency_ms = latency_ms
    if run is not None:
        started = getattr(run, "_tokens_at_step_start", None)
        if started is not None:
            consumed = run.used_tokens - started
            # 不覆盖 _bill 已经写过的值（那是一次真实调用的用量）
            if not step.tokens:
                step.tokens = max(0, consumed)
    step.latency_ms = latency_ms
    await session.commit()


async def _mark_interrupted(session: AsyncSession, run_id: str) -> None:
    """把上次崩溃遗留的 ``running`` 步骤标成 ``interrupted``。

    不标的话，续跑时界面会一直显示一条永远不动的「运行中」。

    同时补上耗时：中断的节点也该告诉用户「它跑了多久才断」，只把状态改掉、
    耗时留空，界面上那一行就是「interrupted / —」，看不出是跑了 3 秒还是 3 分钟。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    """
    now = datetime.now()
    rows = (
        await session.execute(
            select(RunStep).where(RunStep.run_id == run_id, RunStep.status == "running")
        )
    ).scalars().all()
    for step in rows:
        step.status = "interrupted"
        if step.latency_ms is None and step.created_at:
            step.latency_ms = max(0, int((now - step.created_at).total_seconds() * 1000))
    await session.commit()


async def _stage_profile(
    session: AsyncSession, run: Run, llm: tuple[str, str, str] | None
) -> tuple[Any, LlmUsage]:
    """节点：判断课题类型并产出研究画像。

    单独成节点（而不是塞进拆题里）有两个原因：
    一是运行详情能看出「这题被当成哪一类」；二是画像可复用、可回溯，
    拆题跑偏时先看这一行就能判断是分类错了还是资料没找到。

    :param session: 数据库会话。
    :param run: 当前运行。
    :param llm: 模型配置；``None`` 时只走关键词分类。
    :return: ``(画像, 生成画像的用量)``。
    """
    await check_budget(session, run)
    step = await _start_step(session, run, "profile")
    t0 = time.perf_counter()
    usage = LlmUsage()
    profile = keyword_profile(run.topic)
    generated = False
    # 预设覆盖不到（退回通用研究）时，让模型现场写一份；
    if profile.archetype == "通用研究" and llm is not None:
        made = await generate_profile(run.topic, llm)
        if made is not None:
            profile, usage = made
            generated = True
    _bill(run, usage, step)
    await _finish_step(
        session,
        step,
        output={
            "archetype": profile.archetype,
            "dimensions": list(profile.dimensions),
            "source_types": list(profile.source_types),
            "brief": brief(profile),
            "generated": generated,
            "tokens": usage.total,
        },
        latency_ms=int((time.perf_counter() - t0) * 1000),
        run=run,
    )
    return profile, usage


async def _stage_planner(
    session: AsyncSession, run: Run, llm: tuple[str, str, str] | None
) -> tuple[list[str], list[str], str]:
    """节点：拆题，并记账 token 与费用。

    :param session: 数据库会话。
    :param run: 当前运行。
    :param llm: 模型配置；``None`` 表示走规则拆题（调试模式或未配置）。
    :return: ``(问题原句列表, 检索词列表, 收窄后的课题名)``——原句给读者看，短词拿去搜；
        课题名为空串时沿用用户输入的课题。
    """
    await check_budget(session, run)
    # 画像先于拆题：它是独立节点，先落步骤再开 planner，否则界面上顺序颠倒
    profile_out = await _step_output(session, run.id, "profile")
    profile_usage = LlmUsage()
    if profile_out is not None:
        profile = profile_from_output(profile_out, run.topic)
    else:
        profile, profile_usage = await _stage_profile(session, run, llm)
    step = await _start_step(session, run, "planner")
    t0 = time.perf_counter()
    plan, usage = await plan_questions(run.topic, llm, profile_brief=brief(profile))
    # 影响/趋势类课题：价格与规格题最多留一条。
    # 提示词已经写明这条规则，但模型反复把「行业影响」拆成「API 定价 + 参数」——
    # 实测 4 个问题里仍有 1 个是价格题。这里用确定性的过滤兜住，
    # 宁可只剩 3 个产业问题，也不要让报告标题与结论被价格主导。
    if is_industry_topic(run.topic):
        pricing_seen = False
        kept_plan: list[dict[str, str]] = []
        for item in plan:
            if is_pricing_question(item["question"]):
                if pricing_seen:
                    continue
                pricing_seen = True
            kept_plan.append(item)
        if len(kept_plan) >= 3:
            plan = kept_plan
    questions = [item["question"] for item in plan]
    # 一条问题可能对应多条检索词（对比类问题按对象各搜一次），这里展平
    queries = [query for item in plan for query in item["queries"]]
    # 模型把粗糙课题收窄成一句更准的标题，挂在第一条上带出来（见 planner.llm_plan）
    title = str(plan[0].get("title") or "") if plan else ""
    if run.auto_title is False:
        # 用户关掉了「让 agent 起标题」：直接用他写的课题。
        # 注意必须是 `is False`——历史行的该列为 NULL，`not NULL` 会把开关误判成关闭。
        title = ""
    elif len(title) > 30:
        # 硬截断：模型经常无视「≤24 字」，标题过长会撑坏列表与报告页标题
        title = title[:30] + "…"
    # 标题统一：勾了「让 agent 生成标题」就用它当本次运行的课题名，
    # 任务列表、运行详情、报告、导出文件名都取同一个字段，不再各显示各的。
    # 用户原话保留在步骤输出里，便于回溯。
    original_topic = run.topic
    if title:
        run.topic = title
    cost_cents = _bill(run, usage + profile_usage, step)
    await _finish_step(
        session,
        step,
        output={
            "questions": questions,
            "queries": queries,
            "title": title,
            "original_topic": original_topic,
            "profile": profile.archetype,
            "profile_brief": brief(profile),
            "tokens": usage.total,
            "prompt_tokens": usage.prompt,
            "completion_tokens": usage.completion,
            "cache_hit_tokens": usage.cache_hit,
            "cost_cents": step.cost_cents,
            "run_cost_cents": cost_cents,
        },
        latency_ms=int((time.perf_counter() - t0) * 1000),
            run=run,
    )
    return questions, queries, title


#: 出现在 URL 或标题里说明这页更像一手资料，而不是转载/问答。
_AUTHORITY_HINTS = (
    "docs",
    "documentation",
    "official",
    "reference",
    "pricing",
    "guide",
    "manual",
    "spec",
    "文档",
    "官方",
    "规范",
)
#: 顶层域名加分：教育/政府/组织站点通常比个人博客可靠。
_AUTHORITY_TLDS = (".edu", ".gov", ".org", ".ac.")


def _domain_of(url: str) -> str:
    """取 URL 的主机名（去端口、去 www）。"""
    from urllib.parse import urlparse

    host = (urlparse(url).netloc or "").lower()
    return host[4:] if host.startswith("www.") else host


def _clip(text: str | None, limit: int) -> str:
    """按字符数截断，保证写入 varchar 列时不溢出。

    真实事故：学术库的标题超过 255 字符，插入 sources.title 抛 Data too long，
    整个 session 回滚，整条运行作废（城堡、昆虫两题都栽在这里）。

    :param text: 原始文本，``None`` 视为空串。
    :param limit: 目标列的最大字符数。
    :return: 截断后的文本。
    """
    value = text or ""
    return value[:limit]


def _authority_score(hit: Any) -> int:
    """给一条命中打「是否像一手资料」的分：越高越靠前。

    只看 URL 与标题里的通用词，不绑定任何厂商：换到 C++、物理、化学课题时，
    ``cppreference.com``、``arxiv.org``、``nature.com`` 同样会被抬上来，
    而 CSDN、知乎专栏这类转载页拿不到分。

    首页降权：搜索结果里大量是站点首页（``milvus.io/``、``qdrant.tech/``），
    它们只有营销口号；真正能回答架构、定价、基准问题的是深页（``/docs/…``、
    ``/pricing``）。同为一手站点时，深页应当排在首页前面。
    """
    url = getattr(hit, "url", "") or ""
    text = f"{url} {getattr(hit, 'title', '')}".lower()
    score = sum(1 for hint in _AUTHORITY_HINTS if hint in text)
    score += sum(2 for tld in _AUTHORITY_TLDS if tld in _domain_of(url))
    path = urlparse(url).path.strip("/")
    if not path:
        score -= 3
    elif path.count("/") >= 1 and len(path) > 8:
        score += 1
    return score


def _looks_relevant(page_text: str, query: str) -> bool:
    """页面正文是否真的在讲这条检索词。

    用「检索词内容单元被正文覆盖了多少」来判：拉丁文按词、中文按二元组
    （见 :mod:`app.graph.queries`）。早先只要求「页面出现任一英文词」，
    词典页只要标题里有那个词就能过关，这是噪声混进证据的直接原因。

    :param page_text: 标题 + 正文前若干字。
    :param query: 当初用来搜它的检索词。
    :return: 覆盖率达标返回 True。
    """
    return page_is_relevant(page_text, query)


def _source_bucket(hit: Any) -> str:
    """把命中归到抓取桶：官方 / 学术 / 媒体 / 其它。

    分桶的目的不是分类好看，而是**保证每类都有抓取名额**：
    学术与档案类站点在「一手程度」排序里拿不到分，不分桶就会被官方文档挤光。

    :param hit: 一条命中。
    :return: 桶名。
    """
    url = (getattr(hit, "url", "") or "").lower()
    domain = _domain_of(url)
    if "arxiv.org" in domain or "github.com" in domain or domain.endswith((".edu", ".ac.cn")):
        return "academic"
    if any(
        hint in f"{domain} {url}"
        for hint in ("docs.", "official", "developer", "support.", "help.", "api.", "platform.")
    ):
        return "official"
    if any(
        hint in domain
        for hint in (
            "news",
            "sina",
            "sohu",
            "163.com",
            "zhihu",
            "weixin",
            "toutiao",
            "csdn",
            "baidu",
            "douban",
            "ifeng",
            "cnr.cn",
            "66wz",
        )
    ):
        return "media"
    return "other"


def _rank_hits(hits: list[Any]) -> list[Any]:
    """按「一手程度」排序；同分时保留引擎原顺序（sorted 是稳定的）。"""
    return sorted(hits, key=lambda item: -_authority_score(item))


#: 检索词并发度：既要把 HTTP 等待叠起来，又不能触发搜索引擎的限流。
#: 实测 8 条并发 3.6s、单条 0.9s，所以瓶颈是「条数 × 单条延迟」；6 是限流风险与速度的折中。
_SEARCH_CONCURRENCY = 6

#: 深页跟进：最多跟进几个首页、每站最多几条子页。
_DEEP_SITES = 4
_DEEP_PER_SITE = 2

#: 检索服务自带分低于此值直接丢（DeepSeek 搜索：≥1.5 为优质，1.2 以下多为二手站）。
_MIN_SEARCH_SCORE = 1.2


def _is_shallow(url: str) -> bool:
    """这条 URL 是不是「站点首页 / 栏目首页」——这类页面通常只有导航与口号。

    :param url: 命中地址。
    :return: 路径为空或过短时返回 True。
    """
    path = urlparse(url).path.strip("/")
    return len(path) <= 3


def _hit_from_url(url: str) -> Any:
    """把跟出来的深页地址包成统一命中结构（标题先取路径末段）。

    :param url: 子页地址。
    :return: :class:`app.tools.search.SearchHit`。
    """
    from app.tools.search import SearchHit

    slug = urlparse(url).path.strip("/").split("/")[-1].replace("-", " ").replace("_", " ")
    return SearchHit(title=slug or url, url=url, snippet="")


async def _cancel_watch(run_id: str, task: asyncio.Task[Any]) -> None:
    """独立监听取消位，命中就取消给定任务。

    为什么不用同一个 session 在循环里查：检索是并发进行的，多个协程共用一个
    AsyncSession 不安全。这里用独立短连接每秒查一次取消位。

    :param run_id: 运行主键。
    :param task: 需要被取消的任务（检索并发组）。
    """
    from app.db.session import SessionLocal

    while not task.done():
        await asyncio.sleep(1)
        try:
            async with SessionLocal() as probe:
                flag = (
                    await probe.execute(
                        select(Run.cancel_requested).where(Run.id == run_id)
                    )
                ).scalar_one_or_none()
        except Exception:  # noqa: BLE001 - 监听失败不该影响主流程
            continue
        if flag:
            task.cancel()
            return


async def _stage_search(
    session: AsyncSession,
    run: Run,
    queries: list[str],
    llm: tuple[str, str, str] | None = None,
) -> None:
    """节点：逐条检索词去搜，按 URL 去重落 ``sources``。

    :param queries: 短检索词列表（由 planner 产出），不是问题原句。
    :param llm: 模型配置；有模型时对候选来源做一次相关性重排。
    """
    from app.services.settings import get_row

    await check_budget(session, run)
    step = await _start_step(session, run, "search")
    row = await get_row(session)
    # 调试模式一律走 mock：它的定义就是「不依赖外部服务跑通流程」
    search_name = "mock" if row.debug_mode else (row.search_provider or None)
    provider = get_search_provider(search_name, api_key=row.search_api_key or row.llm_api_key)
    t0 = time.perf_counter()
    seen: set[str] = {s.url for s in await get_run_sources(session, run.id)}
    before = len(seen)

    # 先把命中攒起来：正文要挑一部分抓，不能边搜边写库（抓取是并发的）
    pending: list[Any] = []
    dropped: dict[str, int] = {}
    channels: dict[str, int] = {}

    # 检索词之间互不依赖，必须并发：串行时每题 20 条词、每条 1–3 秒，光就是 30–60 秒。
    # 并发度压到 4，既能把等待叠起来，又不至于被搜索引擎当成爬虫限流。
    gate = asyncio.Semaphore(_SEARCH_CONCURRENCY)

    async def _hits_for(query: str) -> tuple[str, list[Any], dict[str, int]]:
        """取一条检索词的命中，返回 ``(检索词, 命中, 各通道条数)``。"""
        async with gate:
            web = await provider.search(query, limit=5)
            counts = {"web": len(web)}
            if not row.debug_mode and is_english_query(query):
                # 英文词既要走网页、也要走论文与代码仓：
                # 官方文档与定价页是**网页**（openai.com/api/pricing 这类），
                # 只发给 arxiv/GitHub 永远拿不到——这正是之前英文词一条网页都没有的原因。
                hits = list(web)
                papers = await search_arxiv(query, limit=3)
                counts["arxiv"] = len(papers)
                repos = await search_github(query, limit=2)
                counts["github"] = len(repos)
                hits += papers + repos
                return query, hits, counts
            return query, web, counts

    # gather() 返回 Future 而不是 coroutine，create_task 不收前者 —— 必须用 ensure_future，
# 否则整条检索直接抛「a coroutine was expected, got <_GatheringFuture pending>」。
    gather_task = asyncio.ensure_future(
        asyncio.gather(*(_hits_for(query) for query in queries))
    )
    watch = asyncio.create_task(_cancel_watch(run.id, gather_task))
    try:
        results = await gather_task
    except asyncio.CancelledError:  # 用户取消：转成正常取消，而不是让运行卡在 running
        raise RunCancelled("用户取消") from None
    finally:
        watch.cancel()
    phase_ms = {"search": int((time.perf_counter() - t0) * 1000)}
    hits_total = 0
    for query, hits, counts in results:
        hits_total += len(hits)
        for channel, number in counts.items():
            channels[channel] = channels.get(channel, 0) + number
        # 一手来源排前面，再去重：先到先得，避免二手转载占位
        for hit in _rank_hits(hits):
            if hit.url in seen:
                continue
            seen.add(hit.url)
            # 检索服务自带的排序分优先：DeepSeek 搜索标 ≥1.5 为优质，低于 1.2 的基本是
            # 二手站与跑题页。这个信号比我们按字面重合算的覆盖率可靠，先用它一刀切。
            if hit.score is not None and hit.score < _MIN_SEARCH_SCORE:
                dropped["low_quality"] = dropped.get("low_quality", 0) + 1
                continue
            # URL 超长（检索 API 的查询串）既存不进 sources.url(512)，也不是文章页
            if len(hit.url or "") > _MAX_URL_CHARS:
                dropped["long_url"] = dropped.get("long_url", 0) + 1
                continue
            # 准入：查词页、与检索词几乎无交集的页面在抓正文前就挡掉
            if is_foreign_page(hit.url, hit.title, run.topic):
                dropped["foreign"] = dropped.get("foreign", 0) + 1
                continue
            reason = reject_reason(hit.url, hit.title, hit.snippet, query, score=hit.score)
            if reason:
                dropped[reason] = dropped.get(reason, 0) + 1
                logger.info(
                    "search.reject", extra={"url": hit.url, "query": query, "reason": reason}
                )
                continue
            pending.append((hit, query))

    # 基准类问题额外接上公认评测仓：通用搜索只会给营销页，对比数字长在这些仓库的
    # README 里。它们是人工挑过的入口，不再过准入（否则会被「覆盖率」误杀）。
    for query in queries:
        for hit in curated_hits(query):
            if hit.url in seen:
                continue
            seen.add(hit.url)
            channels["curated"] = channels.get("curated", 0) + 1
            pending.append((hit, query))

    # 二轮补搜（site: 限定）试过两轮，added 均为 0：正则化的域名发现换不来新页面，
    # 只多两次检索开销，因此撤掉；改进放到排序信号上（_authority_score）。
    site_pass: dict[str, Any] = {"domains": [], "added": 0}

    # 全局按「一手程度」排序后再取抓取目标：不排序的话，第一条查询命中的
    # 二手转载会把名额占满，后面几轮搜到的官方文档根本轮不到抓正文。
    pending = [(hit, query) for hit, query in pending]
    pending.sort(key=lambda pair: -_authority_score(pair[0]))

    # 重排只依赖标题与摘要，不必等正文抓完：和抓取并行跑，能省下一整段模型等待。
    rerank_basis = [hit for hit, _query in pending]
    rerank_task: asyncio.Task | None = None
    if llm is not None and len(rerank_basis) > 3:
        from app.graph.rerank import rerank_candidates

        rerank_task = asyncio.create_task(
            rerank_candidates(
                topic=run.topic,
                questions=queries,
                # 候选上限 60：实测把 150 条一次交给模型重排要 304 秒，
                # 而排序前 60 条之后的结果本来也进不了抓取名额。
                candidates=[
                    {
                        "title": hit.title,
                        "domain": hit.domain,
                        "snippet": (hit.snippet or "")[:200],
                    }
                    for hit in rerank_basis[:_RERANK_MAX_CANDIDATES]
                ],
                llm=llm,
            )
        )

    # 只抓前几条的正文：摘要当线索，正文才是证据来源；抓不到的退回摘要。
    # 名额分配要同时满足两件事：
    #   ① 先按「与这条检索词的相关度」排，其次才看像不像一手资料——
    #      只按一手程度排会让 quickstart 安装页（URL 里带 docs）把所有名额占满，
    #      真要的架构/基准/定价页反而轮不到；
    #   ② 按检索词轮转取，保证每个子问题至少有一个名额，而不是全被前几条查询吃掉。
    ranked_pairs = sorted(
        pending,
        key=lambda pair: -(
            2 * coverage(f"{pair[0].title} {pair[0].snippet}", pair[1])
            + _authority_score(pair[0])
        ),
    )
    by_query: dict[str, list[Any]] = {}
    for hit, query in ranked_pairs:
        by_query.setdefault(query, []).append(hit)
    targets: list[str] = []
    picked: set[str] = set()
    # 检索服务已经回传正文的，直接算抓到，不再自己发请求（省掉 403 与超时）
    fetched: dict[str, str] = {
        hit.url: hit.content[:4000] for hit, _query in pending if hit.content
    }
    for url in fetched:
        picked.add(url)
    fetch_limit = min(_FETCH_LIMIT_MAX, max(_FETCH_LIMIT, len(queries) * 2))
    # 抓取名额按来源类型分桶轮转：只按「像不像官方文档」排序，会把学术站与博物馆站
    # 整个挤掉（实测睡眠剥夺题只抓到 9 页、且全是科普与新闻，判定 21 条候选全否）。
    # 每类给保底名额，剩下的按分数补；类别按画像声明的资料类型映射。
    buckets: dict[str, list[Any]] = {"official": [], "academic": [], "media": [], "other": []}
    for hit, _query in ranked_pairs:
        if hit.url in picked:
            continue
        buckets[_source_bucket(hit)].append(hit)
    per_bucket = max(4, fetch_limit // 4)
    taken: dict[str, int] = {name: 0 for name in buckets}
    progressed = True
    while len(targets) < fetch_limit and progressed:
        progressed = False
        for name, queue in buckets.items():
            if not queue or taken[name] >= per_bucket or len(targets) >= fetch_limit:
                continue
            hit = queue.pop(0)
            taken[name] += 1
            progressed = True
            if hit.url in picked:
                continue
            picked.add(hit.url)
            targets.append(hit.url)
    # 名额还有剩余就按分数补满（不再受单类保底限制）
    if len(targets) < fetch_limit:
        for queue in buckets.values():
            for hit in queue:
                if len(targets) >= fetch_limit:
                    break
                if hit.url in picked:
                    continue
                picked.add(hit.url)
                targets.append(hit.url)
    fetched.update(await fetch_texts(targets, budget=_FETCH_BUDGET_SECONDS))

    # 正文过短的用 DeepSeek Fetch 兜底：JS 渲染页自己只抓得到几百字
    # （实测 platform.claude.com/pricing 仅 340 字），服务端渲染能拿全。
    thin = [url for url in targets if len(fetched.get(url) or "") < _THIN_PAGE_CHARS]
    if thin and row.llm_api_key and not row.debug_mode:
        deep = await asyncio.gather(
            *(fetch_markdown(url, row.llm_api_key) for url in thin[:4])
        )
        for url, text in zip(thin[:4], deep, strict=False):
            if len(text) > len(fetched.get(url) or ""):
                fetched[url] = text[:_MAX_PAGE_CHARS]
    fetched_ok = sum(1 for text in fetched.values() if text)
    phase_ms["fetch"] = int((time.perf_counter() - t0) * 1000) - phase_ms["search"]

    # 深页跟进：搜索结果常落在站点首页，首页只有营销口号；架构、定价、基准都在子页。
    # 只对「首页且已抓到」的命中做一层跟进入口，每站最多两条，避免把预算花在爬站上。
    deep_stats: dict[str, int] = {"sites": 0, "followed": 0, "added": 0}
    shallow = [
        (hit, query)
        for hit, query in pending
        if hit.url in fetched and _authority_score(hit) >= 2
    ][:_DEEP_SITES]
    if shallow:
        deep_stats["sites"] = len(shallow)
        pages = await asyncio.gather(*(fetch_html(hit.url) for hit, _query in shallow))
        extra: list[tuple[Any, str]] = []
        for (hit, query), page in zip(shallow, pages, strict=True):
            for url in deep_links(hit.url, page, limit=_DEEP_PER_SITE):
                if url in seen:
                    continue
                seen.add(url)
                deep_stats["followed"] += 1
                extra.append((_hit_from_url(url), query))
        if extra:
            deep_texts = await fetch_texts([hit.url for hit, _query in extra])
            fetched.update(deep_texts)
            pending.extend(extra)
            deep_stats["added"] = sum(1 for hit, _q in extra if deep_texts.get(hit.url))
            fetched_ok += deep_stats["added"]

    # 正文与检索词毫不相干就丢掉：搜索引擎偶尔会返回「汉语国学」「查古诗」这类噪声页，
    # 它们会把证据位挤掉。用二元组重合度做一次粗筛，阈值压得很低，只挡明显无关的。
    filtered: list[Any] = []
    for hit, query in pending:
        body = fetched.get(hit.url) or ""
        page_text = f"{hit.title} {body[:800]}"
        if body and not _looks_relevant(page_text, query):
            logger.info(
                "search.drop_irrelevant",
                extra={"url": hit.url, "query": query},
            )
            continue
        filtered.append(hit)
    if len(filtered) >= 3:
        pending = filtered
    else:
        pending = [hit for hit, _query in pending]

    # 抓到正文的来源足够时，丢掉「只有摘要」的：摘要页通常是转载，
    # 放进证据池会把一手来源的引用位挤掉。不足 3 篇时才回退保留摘要。
    full_text = [hit for hit in pending if fetched.get(hit.url)]
    if len(full_text) >= 3:
        pending = full_text

    # 模型重排：规则只按「实体词是否出现」粗筛，中文查询仍会漏进词典站一类噪声。
    # 结果按 URL 认领——重排看的是抓取前的那批候选，抓取后 pending 可能已被裁过。
    rerank_stats: dict[str, Any] = {"before": len(pending), "kept": len(pending), "tokens": 0}
    if rerank_task is not None:
        ranked = await rerank_task
        if ranked is not None:
            kept_numbers, usage = ranked
            kept_urls = {
                rerank_basis[number - 1].url
                for number in kept_numbers
                if number - 1 < len(rerank_basis)
            }
            kept_hits = [hit for hit in pending if hit.url in kept_urls]
            # 模型也可能「一条都不留」：那是它的判断，不是故障，但要留痕。
            # 采纳门槛要防它砍太狠：留不足一半就退回规则结果——宁可多几条待筛，
            # 也不要把整个证据池砍到没法写报告（实测它曾从 14 条砍到 2 条）。
            min_keep = max(3, len(pending) // 2)
            rerank_stats["decision"] = "keep" if len(kept_hits) >= min_keep else "keep_nothing"
            if len(kept_hits) >= min_keep:
                pending = kept_hits
                _bill(run, usage, step)
                rerank_stats.update(
                    {"kept": len(pending), "tokens": usage.total, "cost_cents": step.cost_cents}
                )
            else:
                # 采纳门槛是「至少留 2 条」，留不足时退回规则结果；条数要如实记成 0
                rerank_stats["kept"] = 0
                if usage.total:
                    _bill(run, usage, step)
                    rerank_stats.update({"tokens": usage.total, "cost_cents": step.cost_cents})
        else:
            # 重排调用失败不报错，但必须留痕：否则界面上看着「重排跑了」，实际没筛任何东西
            rerank_stats["skipped"] = "model_unavailable_or_invalid_json"
            logger.warning("rerank.skipped", extra={"run_id": run.id})

    for hit in pending:
        body = fetched.get(hit.url) or ""
        session.add(
            Source(
                run_id=run.id,
                url=hit.url,
                title=_clip(hit.title, 255),
                domain=_clip(hit.domain, 255),
                text=body or hit.snippet,
            )
        )

    await _finish_step(
        session,
        step,
        output={
            "questions": len(queries),
            "hits": hits_total,
            "unique": len(seen) - before,
            "dropped": dropped,
            "channels": channels,
            "fetched": fetched_ok,
            "fetch_targets": len(targets),
            "site_pass": site_pass,
            "deep": deep_stats,
            "rerank": rerank_stats,
            # 分阶段耗时：search 慢到底是网络慢、抓取慢，还是重排慢，一眼能看出来
            "phase_ms": {
                **phase_ms,
                "rerank": int((time.perf_counter() - t0) * 1000)
                - phase_ms["search"]
                - phase_ms.get("fetch", 0),
            },
        },
        latency_ms=int((time.perf_counter() - t0) * 1000),
            run=run,
    )


async def _stage_evidence(
    session: AsyncSession,
    run: Run,
    questions: list[str],
    queries: list[str] | None = None,
    llm: tuple[str, str, str] | None = None,
) -> None:
    """节点：从来源里抽可引用句并判定能否回答问题；证据不足的问题补搜一轮。"""
    await check_budget(session, run)
    step = await _start_step(session, run, "evidence_judge")
    t0 = time.perf_counter()
    evidence_count, per_question, diagnose = await _judge_evidence(
        session, run, questions, llm, step
    )
    await session.commit()

    supplement = await _supplement_gaps(
        session, run, questions, queries or [], per_question, llm, diagnose
    )
    evidence_count += int(supplement.get("new_evidence", 0))

    await _finish_step(
        session,
        step,
        # diagnose 只进步骤输出（开发诊断用），不写进报告：
        # 「为什么这题没答」是流水线的问题，不该让读报告的人承担。
        output={"evidence": evidence_count, **supplement, "diagnose": diagnose},
        latency_ms=int((time.perf_counter() - t0) * 1000),
            run=run,
    )


async def _stage_writer(
    session: AsyncSession,
    run: Run,
    questions: list[str],
    llm: tuple[str, str, str] | None,
    *,
    title: str = "",
) -> None:
    """节点：按证据写带角标的报告（模型优先，规则兜底）。"""
    await check_budget(session, run)
    # 写作是一次 30–60 秒的模型调用；用户在此之前点了取消就不该再发起
    await check_cancelled(session, run)
    step = await _start_step(session, run, "writer")
    t0 = time.perf_counter()
    _report, citations, _texts, writer_usage = await _write_report(
        session, run, questions, llm, title=title
    )
    run_cost = _bill(run, writer_usage, step)
    await _finish_step(
        session,
        step,
        output={
            "citations": len(citations),
            "tokens": writer_usage.total,
            "prompt_tokens": writer_usage.prompt,
            "completion_tokens": writer_usage.completion,
            "cache_hit_tokens": writer_usage.cache_hit,
            "cost_cents": step.cost_cents,
            "run_cost_cents": run_cost,
        },
        latency_ms=int((time.perf_counter() - t0) * 1000),
            run=run,
    )


async def _stage_verifier(session: AsyncSession, run: Run) -> None:
    """节点：校验引用是否真的出现在来源里，回填可核查率。"""
    await check_budget(session, run)
    step = await _start_step(session, run, "verifier")
    t0 = time.perf_counter()
    report = await get_report(session, run.id)
    texts = {s.id: (s.text or "") for s in await get_run_sources(session, run.id)}
    verified_ratio, failures = await _verify_report(
        session, report, list(report.citations or []), texts
    )
    await _finish_step(
        session,
        step,
        output={"verified_ratio": verified_ratio, "failures": failures},
        latency_ms=int((time.perf_counter() - t0) * 1000),
            run=run,
    )


async def execute_run(session: AsyncSession, run: Run) -> dict[str, Any]:
    """执行主链路：拆题 → 检索 → 证据判定 → 写报告 → 校验 → （可选）审批 + 沙箱。

    可续跑：每个节点先看 ``run_steps`` 里有没有它的成功记录，有就跳过并复用输出。
    worker 被杀后租约过期、另一个 worker 重新认领，会从这里接着跑，而不是把已完成的
    节点重插一遍——重插既撞 ``(run_id, seq)`` 唯一键，也等于重复花钱。
    断点的真相是业务账簿（``run_steps``），不是 LangGraph 的 checkpoint；
    checkpoint 只负责审批子图那一次中断。

    每个节点开始前调用 :func:`app.graph.budget.check`：超预算或已被取消就停在这里，
    不再往下跑。已产出的报告不会回滚——预算是「不再继续花钱」，不是「毁掉已有结果」。

    :param session: 数据库会话。
    :param run: 已创建的运行，必须处于 ``queued`` 或 ``running``。
    :return: 汇总（子问题数、来源数、耗时、终态）。
    :raises Exception: 真正的执行失败会把运行置为 ``failed`` 后重新抛出，
        保证失败不会留下「假运行中」的记录；取消与超预算走正常返回，不算异常。
    """
    from app.services.settings import resolve_llm

    await _mark_interrupted(session, run.id)
    llm = await resolve_llm(session)
    questions: list[str] = []
    started = time.perf_counter()
    run.status = RunStatus.RUNNING
    run.started_at = run.started_at or datetime.now()
    await session.commit()

    try:
        # 续跑：已经成功过的节点直接跳过，并复用它的输出当下游输入。
        planner_out = await _step_output(session, run.id, "planner")
        if planner_out is None:
            questions, queries, title = await _stage_planner(session, run, llm)
        else:
            questions = [str(q) for q in planner_out.get("questions") or []]
            queries = [str(q) for q in planner_out.get("queries") or []] or questions
            title = str(planner_out.get("title") or "")
            logger.info("run.resume", extra={"run_id": run.id, "skip": "planner"})

        if await _step_output(session, run.id, "search") is None:
            await _stage_search(session, run, queries, llm)

        if await _step_output(session, run.id, "evidence_judge") is None:
            await _stage_evidence(session, run, questions, queries, llm)

        if await _step_output(session, run.id, "writer") is None:
            await _stage_writer(session, run, questions, llm, title=title)

        if await _step_output(session, run.id, "verifier") is None:
            await _stage_verifier(session, run)

        sources = await _sources_count(session, run.id)

        if run.allow_code:
            if await _step_output(session, run.id, "sandbox") is not None:
                logger.info("run.resume", extra={"run_id": run.id, "skip": "sandbox"})
            elif await _has_pending_approval(session, run.id):
                # 上一次已经挂起了审批，续跑只把状态摆回「待确认」，不再发起第二次中断。
                run.status = RunStatus.WAITING_APPROVAL
                await session.commit()
                return _summary(run, questions, sources, started)
            else:
                # 沙箱是可选尾步：预算不够就跳过它，报告照常交付；被取消则直接落终态。
                try:
                    await check_budget(session, run)
                except RunCancelled as exc:
                    await _terminate(
                        session,
                        run,
                        status=RunStatus.CANCELLED,
                        node="cancel",
                        detail={"reason": str(exc), "skipped": "sandbox"},
                    )
                    return _summary(run, questions, sources, started)
                except BudgetExceeded as exc:
                    seq = await _next_seq(session, run.id)
                    session.add(
                        RunStep(
                            run_id=run.id,
                            seq=seq,
                            node="sandbox",
                            status="skipped",
                            output={"skipped": True, "reason": str(exc), **exc.as_dict()},
                        )
                    )
                    run.used_steps = seq
                    await session.commit()
                else:
                    seq = await _next_seq(session, run.id)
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
                        return _summary(run, questions, sources, started)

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
        run.used_steps = await _next_seq(session, run.id) - 1
        run.finished_at = datetime.now()
        # 同 _terminate：跑完了就不该有步骤还挂在 running（重复认领会留下第二份节点）
        await _mark_interrupted(session, run.id)
        await session.commit()
        return _summary(run, questions, sources, started)
    except RunCancelled as exc:  # 取消是正常终态，不记为失败
        await _terminate(
            session,
            run,
            status=RunStatus.CANCELLED,
            node="cancel",
            detail={"reason": str(exc)},
        )
        return _summary(run, questions, await _sources_count(session, run.id), started)
    except BudgetExceeded as exc:
        degraded = await _has_report(session, run.id)
        await _terminate(
            session,
            run,
            status=RunStatus.BUDGET_EXHAUSTED,
            node="budget",
            detail={**exc.as_dict(), "degraded": degraded},
            error=f"budget_exceeded:{exc.limit}",
        )
        return _summary(run, questions, await _sources_count(session, run.id), started)
    except Exception as exc:  # noqa: BLE001 - 任何失败都要落终态
        # 报告已经落库时，失败发生在收尾环节（沙箱/审批/校验），不该标成整次失败：
        # 读者手里有完整报告，标 failed 会让人以为白跑了。
        has_report = (
            await session.execute(select(Report.id).where(Report.run_id == run.id))
        ).scalar_one_or_none() is not None
        run.status = (
            RunStatus.COMPLETED_WITH_ERRORS if has_report else RunStatus.FAILED
        )
        run.error = str(exc)[:500]
        session.add(
            RunStep(
                run_id=run.id,
                seq=await _next_seq(session, run.id),
                node="error",
                status="failed",
                error=str(exc)[:500],
            )
        )
        await session.commit()
        raise


async def delete_run(session: AsyncSession, run_id: str) -> None:
    """删除一次运行及其全部产物。

    子表（步骤 / 来源 / 证据 / 报告 / 审批）在数据库层是 ``ON DELETE CASCADE``，
    所以删主行即可；同时清掉该运行的断点，避免 checkpoints.db 越积越大。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :raises AppError: 运行还在进行中（409）——先取消再删，避免删掉正在写的行。
    """
    run = await get_run(session, run_id)
    running = {
        RunStatus.QUEUED,
        RunStatus.PLANNING,
        RunStatus.RUNNING,
        RunStatus.WAITING_APPROVAL,
    }
    if run.status in running:
        raise AppError(
            ErrorCode.CONFLICT,
            "运行进行中，请先取消再删除",
            status_code=409,
            detail={"hint": "cancel"},
        )

    await session.delete(run)
    await session.commit()
    await _drop_checkpoint(run_id)


async def _drop_checkpoint(run_id: str) -> None:
    """删除该运行在 checkpointer 里的断点。

    运行已经取消，留在库里的中断态没有恢复路径；不删会让 ``data/checkpoints.db``
    随运行数一直长大。清理失败不影响取消本身，只记一条日志。

    :param run_id: 运行主键。
    """
    try:
        from app.graph.checkpoint import get_checkpointer

        checkpointer = await get_checkpointer()
        await checkpointer.adelete_thread(f"run-{run_id}")
    except Exception as exc:  # noqa: BLE001 - 清理失败不该让取消返回 500
        logger.warning("run.cancel_cleanup_failed", extra={"run_id": run_id, "error": str(exc)})


async def _settle_cancel(session: AsyncSession, run: Run) -> None:
    """把没有 worker 在推进的运行直接落成 ``cancelled``。

    同时作废待处理审批并释放租约：否则审批记录会一直挂在待办列表里，
    点下去又因为检查点已删而报冲突。

    :param session: 数据库会话。
    :param run: 当前运行，调用方负责 ``commit``。
    """
    from sqlalchemy import update

    from app.db.models import Approval

    now = datetime.now()
    seq = await _next_seq(session, run.id)
    session.add(
        RunStep(
            run_id=run.id,
            seq=seq,
            node="cancel",
            status="cancelled",
            output={"reason": "用户取消"},
        )
    )
    await session.execute(
        update(Approval)
        .where(Approval.run_id == run.id, Approval.status == "pending")
        .values(status="cancelled", decided_at=now)
    )
    run.status = RunStatus.CANCELLED
    run.used_steps = seq
    run.finished_at = now
    run.worker_id = None
    run.locked_until = None


async def request_cancel(session: AsyncSession, run_id: str) -> Run:
    """请求取消一次运行。

    排队中/待审批的运行没有 worker 在推进，直接落终态；运行中的只置位
    ``cancel_requested``，由 worker 在下一个节点边界自己停下——不跨进程强杀，
    免得留下半写状态。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :return: 取消后的运行；运行中的仍返回 ``running``，表示「已请求，待生效」。
    :raises AppError: 运行不存在 404；已结束 409。
    """
    run = await get_run(session, run_id)
    if run.status in _TERMINAL_STATUSES:
        raise AppError(ErrorCode.CONFLICT, "运行已结束，无法取消", status_code=409)

    run.cancel_requested = True
    settled = run.status in {RunStatus.QUEUED, RunStatus.PLANNING, RunStatus.WAITING_APPROVAL}
    if settled:
        await _settle_cancel(session, run)
    await session.commit()
    if settled:
        await _drop_checkpoint(run.id)
    await session.refresh(run)
    return run
