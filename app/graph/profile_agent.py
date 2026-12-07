"""现场生成研究画像：预设覆盖不到的课题，让模型自己写一份。

为什么需要
    预设只覆盖常见类型（选型、盘点、历史、观念史…）。遇到「某地民俗的当代变迁」
    这种没有预设的课题时，只能退回「通用研究」，等于又失去画像。

怎么做
    一次低温度调用，产出结构化画像；资料类型必须落在 :data:`app.graph.profiles.CHANNELS`
    里，否则被过滤掉。失败返回 ``None``，调用方退回关键词预设。

边界
    只产出画像，不拆题；拆题仍由 planner 按画像执行。
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.core.logging import get_logger
from app.graph.budget import LlmUsage, usage_from_payload
from app.graph.profiles import CHANNELS, ResearchProfile, sanitize

logger = get_logger(__name__)

PROMPT = """你在为一项深度研究做「研究设计」。给定课题，写出这类课题该怎么做的画像。
只输出 JSON，字段固定为：
{"archetype": "类型名（4–8 字，如 学科盘点 / 商业史 / 技术考古）",
 "dimensions": ["5 个维度，见下方硬规则"],
 "source_types": ["该找的资料类型"],
 "search_qualifiers": ["直接拼进检索词的限定词，3 条"],
 "question_style": "问题该怎么问（一句话）",
 "report_shape": "报告该长什么样（结论给什么、用什么表）",
 "acceptance": "一份合格报告的验收标准（一句话）"}

资料类型只能从这些里选：""" + "、".join(sorted(CHANNELS)) + """

**dimensions 硬规则（必须逐条遵守）**
1. 恰好 5 条，每条是一个**名词短语**，6–14 字，不要写成带冒号的解释句；
2. 五条按这个顺序排列，不许调换：
   ①**实体与成果**（有哪些具体的东西：定理、产品、榜单、事件、人物、时间点）
   ②**机制与原因**（这些结果为什么出现、靠什么条件成立）
   ③**分布与差异**（不同子领域/地域/群体/年份之间的差别）
   ④**争议与边界**（哪些说法有争议、证据到哪一步、反例是什么）
   ⑤**变化与影响**（对相邻领域或后来者的影响）
3. **禁止把「时间范围、判定标准、入选口径、方法论」写成维度**——它们属于
   `acceptance` 与开头一句说明，不是研究维度。写进维度的这类内容会被丢弃。
4. 维度必须能被公开资料覆盖；做不到就换成资料能支撑的问法，而不是保留空维度。
5. **每条维度都要锚定课题自身的对象与实际利害，不套行业模板**：
   地铁对通勤与房价的影响题，第⑤条该写「通勤效率的变化」或「沿线居住成本」，
   而不是「对行业格局的影响」「商业模式演变」这类放在哪道题都成立的空壳。
   自查方法：一个维度短语若能原封不动搬进任何别的课题，就是太泛，重写。

**其它要求**
- 第 ① 条必须指向"读者能指名道姓说出的具体结果"，这是报告有用的前提；
- archetype 要短且稳定：同一课题重复生成时应得到同一个类型名；
- search_qualifiers 要具体（如「民俗志」「年报」「官方名录」），不要写「资料」「信息」；
- 不要把所有课题都写成「技术规格对比」：问历史就问分期与转折，问盘点就问范围与出处，
  问观念就问立场与分歧。

**示例（学科盘点类课题）**
{"archetype": "学科盘点",
 "dimensions": ["标志性成果", "方法与工具", "子领域冷热", "验证与争议", "对相邻领域的带动"],
 "source_types": ["学术综述", "论文", "新闻媒体"],
 "search_qualifiers": ["年度综述", "获奖名单", "预印本"],
 "question_style": "问有哪些具名结果、谁做的、验证到哪一步",
 "report_shape": "结论 + 成果清单表（成果/作者/年份/状态）+ 分支叙述",
 "acceptance": "每条成果须给出一手出处与发表状态；未验证的宣称须标注"}"""


async def generate_profile(
    topic: str, llm: tuple[str, str, str], *, timeout: float = 60.0
) -> tuple[ResearchProfile, LlmUsage] | None:
    """让模型为课题现场写一份画像。

    :param topic: 研究课题。
    :param llm: ``(base_url, api_key, model)``。
    :param timeout: 单次调用超时。
    :return: ``(画像, 用量)``；失败或字段不全时返回 ``None``。
    """
    base_url, api_key, model = llm
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": PROMPT},
                        {"role": "user", "content": topic},
                    ],
                },
            )
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
        data = json.loads(payload["choices"][0]["message"]["content"])
        usage = usage_from_payload(payload)
    except Exception as exc:  # noqa: BLE001 - 生成失败就退回关键词预设
        logger.warning("profile.generate_failed", extra={"error": str(exc)})
        return None

    dimensions = [str(item).strip() for item in data.get("dimensions") or [] if str(item).strip()]
    if len(dimensions) < 2:
        return None
    dimensions = _tidy_dimensions(dimensions)
    profile = ResearchProfile(
        archetype=str(data.get("archetype") or "通用研究")[:24],
        dimensions=tuple(dimensions[:6]),
        source_types=tuple(
            str(item).strip() for item in data.get("source_types") or [] if str(item).strip()
        ),
        search_qualifiers=tuple(
            str(item).strip() for item in data.get("search_qualifiers") or [] if str(item).strip()
        ),
        question_style=str(data.get("question_style") or ""),
        report_shape=str(data.get("report_shape") or ""),
        acceptance=str(data.get("acceptance") or ""),
    )
    return sanitize(profile), usage


#: 元信息维度：时间范围、判定标准这类内容不属于「研究维度」。
#: 实测它们一旦排在第一维度，拆题的第一问就会变成"如何界定标准"，
#: 检索随即被引向议程页与评选规则——报告看着完整，却没有一条具体结果。
_META_DIMENSION = re.compile(
    r"(时间窗口|时间范围|起止|判定标准|入选标准|入选口径|评价标准|范围界定|方法论|口径)"
)


def _tidy_dimensions(dimensions: list[str]) -> list[str]:
    """规整模型给的维度：去掉元信息项、压缩长度、保底 3 条。

    :param dimensions: 模型返回的维度列表。
    :return: 至少 3 条、每条不超过 20 字的维度列表。
    """
    cleaned: list[str] = []
    for item in dimensions:
        text = str(item).strip()
        if not text or _META_DIMENSION.search(text):
            continue
        # 带冒号的「解释句」只取冒号前的名词短语
        text = text.split("：")[0].split(":")[0].strip()
        if text and text not in cleaned:
            cleaned.append(text[:20])
    if len(cleaned) < 3:
        for name in ("标志性成果", "机制与争议", "影响与后续"):
            if name not in cleaned:
                cleaned.append(name)
    return cleaned[:6]
