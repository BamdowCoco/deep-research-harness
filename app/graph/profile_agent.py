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
from typing import Any

import httpx

from app.core.logging import get_logger
from app.graph.budget import LlmUsage, usage_from_payload
from app.graph.profiles import CHANNELS, ResearchProfile, sanitize

logger = get_logger(__name__)

PROMPT = """你在为一项深度研究做「研究设计」。给定课题，判断它属于哪类研究，
并写出这类课题该怎么做的画像。只输出 JSON：
{"archetype": "类型名（如 民俗变迁 / 商业史 / 技术考古）",
 "dimensions": ["必须覆盖的 3–6 个维度"],
 "source_types": ["该找的资料类型"],
 "search_qualifiers": ["直接拼进检索词的限定词，2–4 个"],
 "question_style": "问题该怎么问（一句话）",
 "report_shape": "报告该长什么样（结论给什么、用什么表）",
 "acceptance": "一份合格报告的验收标准（一句话）"}

资料类型只能从这些里选：""" + "、".join(sorted(CHANNELS)) + """

要求：
- dimensions 3–6 条，彼此不重叠，且都能靠公开资料覆盖；
- 不要把所有课题都写成「技术规格对比」；问历史就问分期与转折，
  问盘点就问范围与出处，问观念就问立场与分歧；
- search_qualifiers 要具体（如「民俗志」「地方志」「口述史」），不要写「资料」「信息」。"""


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