"""规划：把课题拆成 3–5 个子问题。

有模型时让模型拆，失败或无 key 时用规则拆——规则版保证本地与 CI 可用，
也让评测在没有模型的情况下可复现。

拆题同时回报 token 用量：这是本流水线唯一真正调用模型的地方，预算要能算清账。
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.graph.budget import LlmUsage, estimate_tokens, usage_from_payload
from app.graph.queries import is_bare_generic, is_pricing_question
from app.tools.scholar import is_english_query

logger = get_logger(__name__)

PROMPT = """把研究课题拆成 3–5 个可检索的子问题，只输出 JSON：
{"title": "收窄后的课题名",
 "questions": [{"question": "给读者看的完整问题",
  "queries": ["检索词1", "检索词2"], "en": "英文关键词"}]}

今天是 {today}。「近期 / 最新」按这个日期理解。

title 要求：把用户那句粗糙的课题收窄成一句更准的研究题目（不超过 24 字），
写清对象与范围；不要复述用户原话，也不要写成「研究报告」这类空壳。
**title 必须保住用户课题的核心意图**：用户问「行业影响」就不能改成「推理成本」，
用户问「趋势」就不能缩成「某协议演进」——可以更具体，但不能换题。

**事实类问题的可答性约束**：事实/选型类问题必须能由下面四类页面直接回答——
① 官方文档/规范（参数、架构、限制、版本差异）；
② 定价页/计费说明（档位、计费单位、免费额度）；
③ 论文/基准仓（方法、公开指标、可复现实验）；
④ **行业报告/市场数据/新闻/分析师观点**（商业模式、竞争格局、就业与监管变化）。

**事实/选型类课题**另有一条：凡是要「同一口径实测数字」「三方横评的 QPS/TCO」这类
公开资料里通常不存在的东西，改写成本类文档能答的形态。例：
- 不要问「Qdrant 与 Milvus 谁的回查延迟更低」，改问「两者的索引类型与可调参数差异，
  官方文档各自给出的性能取舍是什么」；
- 不要问「两者的 TCO 差多少」，改问「两者托管版的定价档位与计费单位分别是什么」；
- 不要问「哪个模型更强」，改问「各模型的官方能力说明与定价档位差异」。

**影响 / 趋势 / 行业类课题**（如「AI 对互联网行业的影响」「今年的技术趋势」）：
这类型面问的是**产业变化**，①②③不适用，应主要靠 ④。要求：
- 覆盖「应用形态与产品」「商业模式与竞争格局」「就业与劳动结构」「监管与合规」等维度，
  并注意**不要只盯一个垂直领域**（问「互联网行业」就不能只写搜索引擎广告，
  电商、社交、内容、本地生活都该各有一问）；
- **最多一个问题涉及成本或定价**；
- 问题要问「因此行业会怎样」，而不是「文档怎么规定」。例：
  - 不要问「各平台官方文档如何规定引用来源的展示」，改问「引用式答案让点击率与
    广告位收益发生了什么变化」；
  - 不要问「官方规范有哪些」，改问「内容方与平台围绕抓取的授权关系如何演变」。
- 判断方法：如果去掉价格与参数后课题还剩什么，那些才是该问的问题。

要求：
- 每个问题都必须能由公开资料回答（官方文档、基准测试、定价页、论文、代码仓）；
  不要叠加「具体年份 + 罕见指标」这类组合（例如「2024–2025 年 TCO 实测数据」通常查不到），
  宁可问「两者在托管定价上的差异」这种一定有资料的问题；
- question 之间不重叠，覆盖对象、维度、时间范围；
- **画像里列出的每个维度至少要被一个问题覆盖**：允许把相邻的两个维度合并进同一题，
  但不允许整个维度没有问题对应——画像给了 5 个维度却只拆 3 题，报告必然缺一整块；
- query 必须是 2–8 个词的关键词组合，不要整句、不要问号，专有名词保留；
- query 要带领域限定，避免单词歧义（写 `long context retrieval LLM`，不要只写 `long`；
  写 `lost update database`，不要只写 `lost`）；单词查询一律不接受；
- **检索词的语言跟课题语言一致**：中文课题写中文检索词（专有名词、缩写保留原文，
  如 RAG、Qdrant），英文课题写英文。不要把中文课题整体翻成英文去搜——搜索引擎会
  把中英混杂的词条页、词典页塞进结果，真正的中文资料反而排在后面；
- **每条 query 还要带一个来源限定词**，指明要找哪类资料：官方文档 / 基准测试 / 定价页 /
  源码仓 / 论文 / **行业报告（市场数据、新闻、分析师观点）**
  （英文如 official documentation、benchmark、pricing、github、paper、
  industry report、market data、news、analyst）。
  **影响/趋势类课题至少一半 query 要用行业报告类限定词**——否则搜回来的全是文档与定价页，
  报告只能写成规格对比。
  只有主题词没有资料类型的查询，搜索引擎会用词典页、营销软文填满结果；
- **涉及政策、财政、定价、监管的子问题，至少一条 query 要带行政一手资料限定词**
  （听证会公告、批复、定价文件、征求意见稿、政府网；英文如 public hearing、
  government notice、regulatory filing）。政府一手材料挂在「公告 / 听证 / 批复」
  这类行政词下，学术词搜不到——实测「土地财政 分配效应」颗粒无收，
  换成「地铁票价 听证会公告」直接命中定价文件；
- **对比类问题必须为每个对象各写一条检索词**，再加一条对比词；否则搜索引擎会偏向其中一个对象。
  例：question=「Qdrant 与 Milvus 的最低硬件配置差异」→
  queries=["qdrant minimum hardware requirements", "milvus minimum hardware requirements",
  "qdrant milvus hardware comparison"]；
- 每个问题再给一条 **en**：用英文写这个问题的技术关键词（专有名词照抄），
  用来查论文与代码仓（arxiv / GitHub）。中文课题也必须有 en，它是唯一能拿到
  论文原文与开源实现的入口；
- 只输出 JSON，不要解释。"""


def rule_plan(topic: str) -> list[str]:
    """规则拆题：保证确定性，测试与无 key 场景用。

    能按逗号/分号切出 3 段以上就直接用；否则套用「结论 / 对比 / 风险」三问。

    :param topic: 研究课题。
    :return: 3–5 个互不重叠的子问题。
    """
    base = topic.strip() or "未命名课题"
    parts = [p.strip() for p in re.split(r"[，,；;、]", base) if p.strip()]
    if len(parts) >= 3:
        return parts[:5]
    return [
        f"{base} 的核心结论与关键数据",
        f"{base} 的成本、性能对比",
        f"{base} 的风险、限制与适用边界",
    ]


#: 需要裁剪价格/规格题的画像类型：这两类预设实测会被模型反复拆成「API 定价 + 参数」。
#: 模型生成的画像（如「交通影响评估」）不裁——它们的「成本 / 票价」题是合法维度。
#: 旧门控 is_industry_topic 按课题正则判（含泛化词「影响」），地铁等民生题会被误伤（D32）。
PRICING_TRIM_ARCHETYPES = frozenset({"行业影响", "趋势预测"})


def trim_pricing_questions(
    plan: list[dict[str, str]], archetype: str
) -> list[dict[str, str]]:
    """行业影响 / 趋势预测类画像里，价格与规格题最多留一条。

    提示词已经写明这条规则，但模型反复把「行业影响」拆成「API 定价 + 参数」——
    实测 4 个问题里仍有 1 个是价格题。这里用确定性的过滤兜住，宁可只剩 3 个
    产业问题，也不要让报告标题与结论被价格主导。过滤后不足 3 条时不生效，
    避免把证据池砍到没法写报告。

    :param plan: 拆题输出 ``[{question, queries, ...}]``。
    :param archetype: 画像类型名；只有 :data:`PRICING_TRIM_ARCHETYPES` 里的才裁。
    :return: 过滤后的 plan；非行业画像或过滤后不足 3 条时原样返回。
    """
    if archetype not in PRICING_TRIM_ARCHETYPES:
        return plan
    pricing_seen = False
    kept: list[dict[str, str]] = []
    for item in plan:
        if is_pricing_question(item["question"]):
            if pricing_seen:
                continue
            pricing_seen = True
        kept.append(item)
    return kept if len(kept) >= 3 else plan


#: 每题保留的中文检索词条数。总查询数 = 题数 ×(此值 + 是否有 en)。
#: 实测 DeepSeek 搜索按账号串行排队（3 条并发 ≈ 3× 单条耗时），
#: 所以检索耗时 ≈ 查询条数 × 3–4.5 秒；25 条要 110 秒上下，压到 15 条约 65 秒。
_QUERIES_PER_QUESTION = 2


def trim_queries(plan: list[dict[str, str]]) -> list[dict[str, str]]:
    """压缩每题检索词：保留前 N 条中文 + 1 条英文。

    为什么只留英文一条：英文词是 arxiv/GitHub 的唯一入口，删掉会让学术通道失效；
    中文词按模型给的顺序取前 N 条，通常第一条是「对象 + 资料类型」、第二条是对象本身
    （planner 提示词要求过这两种定向查询）。

    代价：首轮覆盖率下降、补搜触发率上升——D36 的补搜评估已确认补搜能补回这类漏抓，
    所以先压缩再观察，而不是直接删补搜。

    :param plan: 拆题输出 ``[{question, queries, ...}]``。
    :return: 每题的 queries 被裁剪后的新 plan（原对象不被修改）。
    """
    trimmed: list[dict[str, str]] = []
    for item in plan:
        queries = [str(q) for q in item.get("queries") or []]
        chinese = [q for q in queries if not is_english_query(q)]
        english = [q for q in queries if is_english_query(q)]
        kept = chinese[:_QUERIES_PER_QUESTION] + english[:1]
        trimmed.append({**item, "queries": kept or queries})
    return trimmed


async def llm_plan(
    topic: str,
    llm: tuple[str, str, str] | None = None,
    *,
    profile_brief: str = "",
) -> tuple[list[dict[str, str]] | None, LlmUsage]:
    """让模型拆题。

    :param topic: 研究课题。
    :param llm: ``(base_url, api_key, model)``；``None`` 表示这次运行不调模型
        （调试模式或未配置），直接返回 ``(None, 0)`` 由调用方走规则拆题。
    :return: ``([{question, queries}], 用量)``；网络失败或 JSON 非法返回 ``(None, LlmUsage())``。
    """
    settings = get_settings()
    if llm is None:
        return None, LlmUsage()
    base_url, api_key, model = llm
    # 用 replace 而不是 format：提示词里含 JSON 示例的花括号，format 会把它们当占位符
    system_prompt = PROMPT.replace("{today}", datetime.now().strftime("%Y-%m-%d"))
    # 研究画像：告诉模型「这是哪类课题、该覆盖哪些维度、该找哪类资料」。
    # 没有这一段，所有课题都会被拆成「官方文档 + 定价 + 参数」。
    if profile_brief:
        system_prompt = f"{system_prompt}\n\n【本次课题的研究画像】\n{profile_brief}"
    try:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
            response = await client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": topic},
                    ],
                },
            )
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
        content = payload["choices"][0]["message"]["content"]
        data: dict[str, Any] = json.loads(content)
        items = _normalize_plan(data.get("questions") or [])
        if not items:
            return None, LlmUsage()
        # 模型顺手把粗糙课题收窄成一句更准的标题：它是唯一看过全部子问题的角色。
        # 挂在第一条上带出去，避免为了一个字段改动整条调用链的返回结构。
        title = " ".join(str(data.get("title") or "").split())
        if title:
            items[0]["title"] = title[:120]
        usage = usage_from_payload(payload)
        if usage.total == 0:
            estimate = estimate_tokens(system_prompt, topic, content)
            usage = LlmUsage(prompt=estimate * 2 // 3, completion=estimate // 3)
        return items[:5], usage
    except Exception as exc:  # noqa: BLE001 - 任何异常都回退规则
        logger.warning("planner.llm_failed", extra={"error": str(exc)})
        return None, LlmUsage()


def _normalize_plan(raw: list[Any]) -> list[dict[str, str]]:
    """把模型输出规整成 ``[{question, query}]``。

    兼容两种写法：字符串（旧格式 / 模型偷懒）与对象（新格式）。
    缺少 ``query`` 时退回 ``question``，保证后续检索总有关键词可用。

    :param raw: 模型返回的 ``questions`` 数组。
    :return: 规整后的列表，可能为空。
    """
    items: list[dict[str, Any]] = []
    for entry in raw:
        if isinstance(entry, str):
            text = entry.strip()
            if text:
                items.append({"question": text, "queries": [text]})
            continue
        if not isinstance(entry, dict):
            continue
        question = str(entry.get("question") or "").strip()
        raw_queries = entry.get("queries")
        if raw_queries is None:
            raw_queries = entry.get("query")
        if isinstance(raw_queries, str):
            queries = [raw_queries.strip()]
        elif isinstance(raw_queries, list):
            queries = [str(q).strip() for q in raw_queries if str(q).strip()]
        else:
            queries = []
        if not question and not queries:
            continue
        # 裸通用词（只有 long / managed 这种）必然招来词典页，留在检索列表里只会浪费名额
        queries = [item for item in queries if not is_bare_generic(item)]
        # 英文关键词单独给一条：它路由到 arxiv / GitHub，是论文与代码仓的唯一入口
        english = " ".join(str(entry.get("en") or entry.get("en_query") or "").split())
        if english and english not in queries:
            queries.append(english)
        if not queries and question:
            queries = [question]
        if not queries:
            continue
        items.append({"question": question or queries[0], "queries": queries})
    return items


async def suggest_title(
    topic: str, llm: tuple[str, str, str], *, timeout: float = 45.0
) -> str | None:
    """给用户一个「更合适的标题」建议，由用户决定要不要采纳。

    为什么不再自动改：agent 生成的标题不一定合适（实测把「AI 对互联网行业的影响」
    改成「AI 推理成本与协议演进」），用户应该有采纳与否的权力，并能重复生成。

    :param topic: 用户原课题。
    :param llm: ``(base_url, api_key, model)``。
    :param timeout: 单次调用超时。
    :return: 建议标题（≤30 字）；失败返回 ``None``。
    """
    base_url, api_key, model = llm
    prompt = (
        f"课题：{topic}\n\n"
        "请把它收窄成一句更准确、便于检索与归档的研究标题。要求：\n"
        "- 不超过 24 字；保住原意，不得替换成更窄的技术主题（问「影响」不能改成问「成本」）；\n"
        "- 不要写成「研究报告」「深度分析」这类空壳；\n"
        "- 只输出标题本身，不要引号、不要解释。"
    )
    try:
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    f"{base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model,
                        "temperature": 0,
                        "messages": [
                            {"role": "system", "content": "你只输出一个中文标题。"},
                            {"role": "user", "content": prompt},
                        ],
                    },
                )
                response.raise_for_status()
                payload = response.json()
    except Exception as exc:  # noqa: BLE001 - 生成失败就告诉前端
        logger.warning("title.suggest_failed", extra={"error": str(exc)})
        return None

    text = str(payload["choices"][0]["message"]["content"]).strip().strip('"“”')
    text = text.splitlines()[0].strip() if text else ""
    if not text:
        return None
    return text[:30] + ("…" if len(text) > 30 else "")


async def plan_questions(
    topic: str,
    llm: tuple[str, str, str] | None = None,
    *,
    profile_brief: str = "",
) -> tuple[list[dict[str, str]], LlmUsage]:
    """拆题入口：优先模型，失败回退规则。

    :param topic: 研究课题。
    :param llm: ``(base_url, api_key, model)``，为 ``None`` 时走规则拆题。
    :param profile_brief: 研究画像说明（见 :mod:`app.graph.profiles`）；
        传进来就拼进系统提示词，让拆题按这类课题的维度与资料类型走。
    :return: ``([{question, queries}], 用量)``；规则拆题时用量为 0，不会返回空列表。
    """
    planned, tokens = await llm_plan(topic, llm, profile_brief=profile_brief)
    if planned:
        return planned, tokens
    return [{"question": q, "queries": [q]} for q in rule_plan(topic)], LlmUsage()

