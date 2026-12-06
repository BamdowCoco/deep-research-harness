"""环节质量检查：把一次运行的子问题、证据、报告拆开体检，输出可读报告。

为什么要单独做这一步
    评测脚本只回答「跑没跑通、覆盖几题」，回答不了「哪里开始变差」。
    质量会同时从三个地方漏掉：子问题本身不可答、证据集中在少数来源、
    报告里出现检索过程的元评论。这三处需要分开看、分开记，才能定位到该改哪。

检查什么
    - 子问题：数量、是否互相重复、每个问题拿到几条证据、缺证据的有几个；
    - 证据：总量与分布、低分占比、一手域名占比、域名集中度；
    - 报告：字数、引用数、编号是否连续、引用能否落到来源、缺口说明是否出现、
      是否出现「检索过程」元评论、表格是否留了占位符。

边界
    只看已落库的数据，不重新检索、不调模型，所以可重复、零成本；
    它给的是「哪里值得看」，不是「写得对不对」——内容正确性仍由人判断。

用法：
    uv run python scripts/check_quality.py                 # 最近 6 次完成的运行
    uv run python scripts/check_quality.py --run <run_id>  # 指定一次
    uv run python scripts/check_quality.py --latest 3      # 最近 3 次
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.db.models import Evidence, Report, Run, RunStatus, RunStep, Source
from app.db.session import SessionLocal
from app.graph.queries import cjk_grams, latin_terms

OUT_DIR = Path(__file__).resolve().parent.parent / "evals" / "quality"

#: 一手来源的通用特征：学术、代码、官方文档，不绑定具体厂商。
FIRST_HAND_HINTS = ("docs.", "documentation", "official", "benchmark", "arxiv.org", "github.com")
FIRST_HAND_TLDS = (".edu", ".gov", ".ac.")

#: 报告里不该出现的「检索过程」元评论（写报告不是写调试日志）。
META_TALK = re.compile(r"(检索|搜索|命中|返回)的?(结果|条目)?[^。]{0,12}(词典|词典站|影视|不相关)")
#: 允许出现的「资料缺口」说明。
GAP_TALK = re.compile(r"(资料未|未给出|未涵盖|缺(少|口)|无法量化|未找到)")

_CITE = re.compile(r"\[(\d+)\]")
_TABLE_ROW = re.compile(r"^\|.*\|$", re.M)


def _doc_similarity(left: str, right: str) -> float:
    """两个子问题的相似度，用与证据打分同一套单元（拉丁词 + 中文二元组）。

    :param left: 问题 A。
    :param right: 问题 B。
    :return: 0–1；任一方没有内容单元时返回 0。
    """
    def units(text: str) -> set[str]:
        return latin_terms(text) | cjk_grams(text)

    a, b = units(left), units(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _first_hand(domain: str) -> bool:
    """域名是否更像一手来源（学术 / 代码 / 官方文档）。

    :param domain: 域名。
    :return: 命中通用特征返回 True。
    """
    lowered = (domain or "").lower()
    if any(hint in lowered for hint in FIRST_HAND_HINTS):
        return True
    return any(lowered.endswith(tld) for tld in FIRST_HAND_TLDS)


def _check_questions(questions: list[str], per_question: dict[str, int]) -> dict:
    """子问题体检：重复、无证据、证据分布。

    :param questions: 子问题列表。
    :param per_question: 每个问题的证据条数。
    :return: 指标与问题清单。
    """
    duplicates = []
    for i, left in enumerate(questions):
        for right in questions[i + 1 :]:
            if _doc_similarity(left, right) >= 0.6:
                duplicates.append((left, right))

    counts = [per_question.get(q, 0) for q in questions]
    thin = [q for q, n in zip(questions, counts, strict=True) if n < 2]
    return {
        "count": len(questions),
        "count_ok": 3 <= len(questions) <= 6,
        "duplicates": duplicates,
        "no_evidence": [q for q, n in zip(questions, counts, strict=True) if n == 0],
        "thin_evidence": thin,
        "per_question": counts,
        "min": min(counts) if counts else 0,
        "max": max(counts) if counts else 0,
    }


def _check_evidence(sources: list[Source], evidence: list[Evidence]) -> dict:
    """证据体检：数量、低分占比、域名分布与一手占比。

    :param sources: 来源列表。
    :param evidence: 证据列表。
    :return: 指标。
    """
    domain_of_source = {s.id: s.domain for s in sources}
    domains = Counter(domain_of_source.get(e.source_id, "?") for e in evidence)
    total = len(evidence)
    low = sum(1 for e in evidence if (e.relevance or 0) < 0.12)
    first_hand = sum(1 for e in evidence if _first_hand(domain_of_source.get(e.source_id, "")))
    return {
        "total": total,
        "low_score": low,
        "low_ratio": round(low / total, 3) if total else 0.0,
        "first_hand": first_hand,
        "first_hand_ratio": round(first_hand / total, 3) if total else 0.0,
        "domains": domains.most_common(6),
        "distinct_domains": len(domains),
        "top_domain_share": round(domains.most_common(1)[0][1] / total, 3) if total else 0.0,
    }


def _check_report(markdown: str, citations: list[int], source_ids: set[int]) -> dict:
    """报告体检：引用、缺口说明、元评论、表格占位。

    :param markdown: 报告正文。
    :param citations: 报告引用的来源 id 序列。
    :param source_ids: 本次运行全部来源 id。
    :return: 指标与问题清单。
    """
    numbers = [int(n) for n in _CITE.findall(markdown)]
    unique = sorted(set(numbers))
    continuous = unique == list(range(1, len(unique) + 1)) if unique else True
    placeholder_rows = [
        row for row in _TABLE_ROW.findall(markdown) if row.count("—") >= 2 and "---" not in row
    ]
    return {
        "chars": len(markdown),
        "cite_marks": len(numbers),
        "cite_numbers": len(unique),
        "cites_continuous": continuous,
        "unused_citations": sorted(set(citations) - source_ids),
        "gap_notes": len(GAP_TALK.findall(markdown)),
        "meta_talk": META_TALK.findall(markdown),
        "placeholder_rows": len(placeholder_rows),
        "uncovered_section": "未覆盖" in markdown,
    }


def _render(run: Run, questions: dict, evidence: dict, report: dict, steps: list[RunStep]) -> str:
    """把三项体检结果渲染成 Markdown。

    :param run: 运行。
    :param questions: 子问题体检结果。
    :param evidence: 证据体检结果。
    :param report: 报告体检结果。
    :param steps: 步骤列表（用于耗时与丢弃统计）。
    :return: Markdown 文本。
    """
    lines = [
        f"# 质量检查：{run.topic}",
        "",
        f"- 运行：`{run.id}`",
        f"- 状态：{run.status}　步骤：{run.used_steps}　"
        f"token：{run.used_tokens}（输入 {run.used_prompt_tokens} / 输出 "
        f"{run.used_completion_tokens}，缓存 {run.used_cache_hit_tokens}）",
        f"- 费用：{run.used_cost_cents} 分",
        "",
        "## 1. 子问题",
        "",
        f"- 数量：{questions['count']}（{'合规' if questions['count_ok'] else '不在 3–6 区间'}）",
        f"- 证据分布：最少 {questions['min']} 条 / 最多 {questions['max']} 条",
        f"- 零证据：{len(questions['no_evidence'])} 个"
        f"{'　' + '；'.join(questions['no_evidence']) if questions['no_evidence'] else ''}",
        f"- 证据偏薄（<2 条）：{len(questions['thin_evidence'])} 个",
        f"- 疑似重复：{len(questions['duplicates'])} 对"
        + (
            "　" + "；".join(f"「{a}」≈「{b}」" for a, b in questions["duplicates"])
            if questions["duplicates"]
            else ""
        ),
        "",
        "## 2. 证据",
        "",
        f"- 总条数：{evidence['total']}",
        f"- 低分（<0.12）：{evidence['low_score']} 条（{evidence['low_ratio']:.0%}）",
        f"- 一手域名占比：{evidence['first_hand_ratio']:.0%}"
        f"（{evidence['first_hand']}/{evidence['total']}）",
        f"- 域名数：{evidence['distinct_domains']}，"
        f"最大单域名占比 {evidence['top_domain_share']:.0%}",
        f"- 分布：{'、'.join(f'{d} {n}' for d, n in evidence['domains'])}",
        "",
        "## 3. 报告",
        "",
        f"- 字数：{report['chars']}",
        f"- 引用角标：{report['cite_marks']} 处，覆盖 {report['cite_numbers']} 个来源",
        f"- 编号连续 1..k：{'是' if report['cites_continuous'] else '否'}",
        f"- 缺口说明（资料未…）：{report['gap_notes']} 处",
        f"- 未覆盖问题小节：{'有' if report['uncovered_section'] else '无'}",
        f"- 检索过程元评论：{len(report['meta_talk'])} 处"
        + (f"　{'；'.join(report['meta_talk'])}" if report["meta_talk"] else ""),
        f"- 表格占位行：{report['placeholder_rows']}",
        "",
        "## 4. 步骤耗时与检索统计",
        "",
        "| 节点 | 状态 | 耗时 | token | 说明 |",
        "|---|---|---|---|---|",
    ]
    for step in steps:
        if not step.latency_ms:
            seconds = "—"
        elif step.latency_ms < 1000:
            seconds = f"{step.latency_ms}ms"
        else:
            seconds = f"{step.latency_ms / 1000:.1f}s"
        detail = ""
        payload = step.output or {}
        if isinstance(payload, dict):
            if step.node == "search":
                detail = (
                    f"丢弃 {payload.get('dropped') or {}}；通道 {payload.get('channels') or {}}；"
                    f"抓取 {payload.get('fetched')} 篇"
                )
            elif step.node == "evidence_judge":
                detail = f"证据 {payload.get('evidence')}，补搜 {payload.get('supplemented')} 次"
            elif step.node == "writer":
                detail = f"引用 {payload.get('citations')} 处"
        lines.append(f"| {step.node} | {step.status} | {seconds} | {step.tokens} | {detail} |")

    issues = []
    if questions["no_evidence"]:
        issues.append("有子问题零证据：要么检索词写得太窄，要么该问题本身不可由公开资料回答。")
    if questions["duplicates"]:
        issues.append("子问题重复：拆题时没有做去重，报告会重复论证同一件事。")
    if evidence["low_ratio"] > 0.35:
        issues.append("低分证据偏多：准入或打分仍偏松，写进正文会稀释可信度。")
    if evidence["first_hand_ratio"] < 0.3:
        issues.append("一手来源偏少：结论容易依赖二手解读，建议加强论文/官方文档通道。")
    if report["meta_talk"]:
        issues.append("报告出现检索过程元评论：写作提示词需要再收紧。")
    if report["placeholder_rows"]:
        issues.append("表格仍有整行占位：应在写作后清理。")
    if not report["uncovered_section"] and questions["no_evidence"]:
        issues.append("有零证据问题却没写「未覆盖」小节：读者会以为全部问题都答了。")
    lines += ["", "## 5. 值得处理的问题", ""]
    lines += [f"- {item}" for item in issues] or ["- 未发现结构性问题（内容正确性仍需人工判断）"]
    return "\n".join(lines) + "\n"


def _source_ids(citations: object) -> list[int]:
    """把 ``reports.citations`` 规整成来源 id 列表。

    这一列历史上存过两种形状：纯 id 数组，以及带 url/title 的对象数组。
    体检只关心 id，所以在入口处统一，避免每处调用点都判类型。

    :param citations: 数据库里读出来的原值。
    :return: 来源 id 列表；无法识别的项跳过。
    """
    if not isinstance(citations, list):
        return []
    ids: list[int] = []
    for item in citations:
        if isinstance(item, int):
            ids.append(item)
        elif isinstance(item, dict):
            raw = item.get("source_id") or item.get("id")
            if isinstance(raw, int):
                ids.append(raw)
    return ids


async def inspect(run_id: str, *, with_agent: bool = False) -> str:
    """体检一次运行并写出报告文件。

    :param run_id: 运行主键。
    :param with_agent: 是否额外让模型做一次定性评审（会消耗少量 token）。
    :return: 生成的 Markdown 文本。
    """
    async with SessionLocal() as session:
        run = (
            await session.execute(select(Run).where(Run.id == run_id))
        ).scalar_one()
        steps = (
            await session.execute(
                select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq)
            )
        ).scalars().all()
        sources = (
            await session.execute(select(Source).where(Source.run_id == run_id))
        ).scalars().all()
        evidence = (
            await session.execute(select(Evidence).where(Evidence.run_id == run_id))
        ).scalars().all()
        report_row = (
            await session.execute(select(Report).where(Report.run_id == run_id))
        ).scalar_one_or_none()

    planner = next((s for s in steps if s.node == "planner"), None)
    questions = list((planner.output or {}).get("questions") or []) if planner else []
    per_question: dict[str, int] = {q: 0 for q in questions}
    for item in evidence:
        key = item.question or ""
        if key in per_question:
            per_question[key] += 1
        else:
            per_question[key] = per_question.get(key, 0) + 1

    markdown = report_row.markdown if report_row else ""
    citations = _source_ids(report_row.citations if report_row else [])

    text = _render(
        run,
        _check_questions(questions, per_question),
        _check_evidence(list(sources), list(evidence)),
        _check_report(markdown, citations, {s.id for s in sources}),
        list(steps),
    )
    text += _gap_section(list(steps))
    if with_agent:
        text += await _agent_review(run.topic, questions, list(sources), list(evidence), markdown)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"{run_id}-quality.md").write_text(text, encoding="utf-8")
    return text


#: 让模型当评审时用的提示词。
#: 要求它**逐题、逐条证据**地举证，而不是给一句「证据不足」的结论——
#: 泛泛的评语无法指导改动，必须能指到「第 2 题的证据 3 说的是安装依赖，答不了这个问题」。
REVIEW_PROMPT = """你是这份研究报告的评审。只输出 JSON，字段严格如下：
{"scores": {"questions": 0-10, "evidence": 0-10, "report": 0-10},
 "verdict": "一句话结论（说清最拖后腿的是哪一环）",
 "question_review": [
   {"question": "子问题原文（前 20 字即可）",
    "answerable": "是/否/部分",
    "evidence_count": 该问题的证据条数,
    "on_topic_evidence": 其中真正能回答它的证据条数,
    "problem": "该问题在证据或表述上的具体问题；没问题写「无」"}
 ],
 "evidence_review": [
   {"quote": "证据原句前 30 字",
    "why_not_usable": "它为什么答不了对应问题（缺数字/答错问题/纯营销/安装说明/重复）"}
 ],
 "citation_review": [
   {"claim": "报告里的论断（前 30 字）",
    "cited": "它引用的编号，如 [3]",
    "supported": "是/否",
    "why": "该编号的原句支撑不了这个论断的具体原因"}
 ],
 "actions": ["可直接执行的改动：改哪一步、改成什么，按优先级排序"]}

评分口径（0–10，整数）：
- questions：子问题是否互不重叠、是否每一条都能被公开资料回答（官方文档/定价页/论文）；
  有 1 条不可答 = 最多 6 分；有 2 条以上不可答 = 最多 4 分。
- evidence：证据能否直接支撑对应子问题、是否一手来源、是否含具体数字或事实；
  只有泛泛介绍而没有可引用事实 = 最多 4 分；证据与问题错位 = 最多 3 分。
- report：结论是否由证据推出、引用是否对得上、有无检索过程元评论；
  出现无证据支撑的推荐结论 = 最多 4 分；引用错配超过 2 处 = 最多 5 分。

硬性要求：
- 每个子问题都要在 question_review 里出现一次，answerable 与 evidence_count 必须基于
  我给的数据，不要臆测。
- evidence_review 至少列 3 条具体证据（不足 3 条就按实际条数列）。
- 不要复述指标数字串，只 judge 内容。
- 宁可低分也不要给面子分；但每一条低分都要能指到具体某句/某条。"""


async def _agent_review(
    topic: str,
    questions: list[str],
    sources: list[Source],
    evidence: list[Evidence],
    markdown: str,
) -> str:
    """让配置的模型对这次运行做一次定性评审。

    为什么在规则体检之外还要它：规则能数出「一手占比 22%」，但数不出
    「这段结论其实没被证据支撑」。两类检查互补，规则负责可复现，模型负责看内容。

    :param topic: 课题。
    :param questions: 子问题。
    :param sources: 来源。
    :param evidence: 证据。
    :param markdown: 报告正文。
    :return: 追加到体检报告里的 Markdown 小节。
    """
    import httpx

    from app.services.settings import resolve_llm

    async with SessionLocal() as session:
        llm = await resolve_llm(session)
    if llm is None:
        return "\n## 6. 模型评审\n\n未配置模型，跳过。\n"

    source_of = {s.id: s for s in sources}
    lines = [f"课题：{topic}", "", "子问题："]
    lines += [f"- {q}" for q in questions]
    lines.append("")
    lines.append("证据（问题 | 域名 | 原句）：")
    for item in evidence[:60]:
        source = source_of.get(item.source_id)
        domain = source.domain if source else "?"
        lines.append(f"- {item.question} | {domain} | {(item.quote or '')[:160]}")
    lines += ["", "报告全文：", markdown[:6000]]

    base_url, api_key, model = llm
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": REVIEW_PROMPT},
                        {"role": "user", "content": "\n".join(lines)},
                    ],
                },
            )
            response.raise_for_status()
            payload = response.json()
        raw = payload["choices"][0]["message"]["content"]
        review = json.loads(raw)
    except Exception as exc:  # noqa: BLE001 - 评审失败不该让体检整体失败
        return f"\n## 6. 模型评审\n\n调用失败：{exc}\n"

    scores = review.get("scores") or {}
    out = [
        "",
        "## 6. 模型评审（10 分制）",
        "",
        f"- 子问题 **{scores.get('questions', '?')}/10**　"
        f"证据 **{scores.get('evidence', '?')}/10**　报告 **{scores.get('report', '?')}/10**",
        f"- 结论：{review.get('verdict') or '—'}",
        "",
        "### 逐题",
        "",
        "| 子问题 | 可答 | 证据数 | 切题证据 | 具体问题 |",
        "|---|---|---|---|---|",
    ]
    for item in review.get("question_review") or []:
        out.append(
            f"| {str(item.get('question'))[:26]} | {item.get('answerable', '?')} | "
            f"{item.get('evidence_count', '?')} | {item.get('on_topic_evidence', '?')} | "
            f"{str(item.get('problem') or '无')[:60]} |"
        )

    out += ["", "### 不能用的证据", ""]
    for item in review.get("evidence_review") or []:
        out.append(f"- 「{str(item.get('quote'))[:30]}」——{item.get('why_not_usable', '')}")

    out += ["", "### 引用核对", "", "| 论断 | 引用 | 撑得住 | 原因 |", "|---|---|---|---|"]
    for item in review.get("citation_review") or []:
        out.append(
            f"| {str(item.get('claim'))[:26]} | {item.get('cited', '?')} | "
            f"{item.get('supported', '?')} | {str(item.get('why') or '')[:50]} |"
        )

    out += ["", "### 可执行的改动（按优先级）", ""]
    out += [f"{i}. {item}" for i, item in enumerate(review.get("actions") or [], 1)] or ["- 无"]
    return "\n".join(out) + "\n"


def _gap_section(steps: list[RunStep]) -> str:
    """把证据判定的 diagnose 汇总成「缺口分类」，只进开发体检、不进报告。

    三类缺口对应三种修法：
    - **未命中**：检索/抓取没带回任何相关句子 → 查检索词与抓取名额；
    - **判定全否**：有候选但模型认为都答不了 → 查抓到的页面是不是答非所问；
    - **证据不足**：有 1 条但不到 2 条 → 查该题的资料是否本就稀薄。

    :param steps: 本次运行的步骤。
    :return: Markdown 小节。
    """
    step = next((item for item in steps if item.node == "evidence_judge"), None)
    diagnose = ((step.output or {}) if step else {}).get("diagnose") or {}
    if not diagnose:
        return ""
    buckets = {"未命中": [], "判定全否": [], "证据不足": []}
    for question, info in diagnose.items():
        candidates = int(info.get("candidates", 0) or 0)
        kept = int(info.get("kept", 0) or 0)
        if candidates == 0:
            buckets["未命中"].append(question)
        elif kept == 0:
            buckets["判定全否"].append(question)
        elif kept < 2:
            buckets["证据不足"].append(question)
    lines = ["", "## 5. 缺口分类（开发侧，不写入报告）", ""]
    for label, items in buckets.items():
        detail = "　" + "；".join(q[:24] for q in items) if items else ""
        lines.append(f"- **{label}**：{len(items)} 题{detail}")
    return "\n".join(lines) + "\n"


def _summary_row(run_id: str, topic: str, lines: list[str], issues: str) -> dict[str, str]:
    """从单份报告里抽出几列，拼成汇总表的一行。

    :param run_id: 运行 id。
    :param topic: 课题。
    :param lines: 报告文本按行拆开。
    :param issues: 「值得处理的问题」小节原文。
    :return: 一行数据。
    """
    def pick(prefix: str) -> str:
        for line in lines:
            if line.startswith(prefix):
                return line.removeprefix(prefix).strip().strip("- ").strip()
        return "—"

    return {
        "run_id": run_id[:8],
        "topic": topic,
        "questions": pick("- 数量："),
        "zero_evidence": pick("- 零证据："),
        "evidence": pick("- 总条数："),
        "first_hand": pick("- 一手域名占比："),
        "chars": pick("- 字数："),
        "citations": pick("- 引用角标："),
        "issues": issues.replace("\n", " ").replace("- ", "").strip(),
    }


def _write_summary(rows: list[dict[str, str]]) -> None:
    """把多份体检结果写成一张对比表。

    :param rows: 每行一条运行记录。
    """
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    lines = [
        "# 质量检查汇总",
        "",
        f"生成时间：{datetime.now():%Y-%m-%d %H:%M}　运行数：{len(rows)}",
        "",
        "| 运行 | 课题 | 子问题 | 零证据 | 证据 | 一手占比 | 字数 | 引用 | 值得处理 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row['run_id']} | {row['topic']} | {row['questions']} | {row['zero_evidence']} | "
            f"{row['evidence']} | {row['first_hand']} | {row['chars']} | {row['citations']} | "
            f"{row['issues'] or '无'} |"
        )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"summary-{stamp}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


async def main() -> None:
    parser = argparse.ArgumentParser(description="环节质量检查")
    parser.add_argument("--run", help="指定运行 id")
    parser.add_argument("--latest", type=int, default=6, help="检查最近几次完成的运行")
    parser.add_argument(
        "--agent", action="store_true", help="额外让配置的模型做定性评审（消耗少量 token）"
    )
    args = parser.parse_args()

    if args.run:
        run_ids = [args.run]
    else:
        async with SessionLocal() as session:
            run_ids = (
                await session.execute(
                    select(Run.id)
                    .where(Run.status == RunStatus.COMPLETED)
                    .order_by(Run.seq_no.desc())
                    .limit(args.latest)
                )
            ).scalars().all()

    summary = []
    rows: list[dict[str, str]] = []
    for run_id in run_ids:
        text = await inspect(run_id, with_agent=args.agent)
        lines = text.splitlines()
        topic = lines[0].removeprefix("# 质量检查：") if lines else run_id
        issues = "\n".join(lines[lines.index("## 5. 值得处理的问题") + 2 :]).strip()
        print(f"\n=== {topic}  ({run_id})")
        print(issues)
        summary.append({"run_id": run_id, "topic": topic})
        rows.append(_summary_row(run_id, topic, lines, issues))

    if rows:
        _write_summary(rows)
    print(f"\n报告已写入 {OUT_DIR}（{len(summary)} 份 + 汇总）")


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
