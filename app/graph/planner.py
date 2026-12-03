"""规划：把课题拆成 3–5 个子问题。

有模型时让模型拆，失败或无 key 时用规则拆——规则版保证本地与 CI 可用，
也让评测在没有模型的情况下可复现。
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

PROMPT = """把研究课题拆成 3–5 个可检索的子问题，只输出 JSON：
{"questions": ["...", "..."]}
要求：子问题之间不重叠，覆盖对象、维度、时间范围；不要问“是什么”，要能搜到证据。"""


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


async def llm_plan(topic: str) -> list[str] | None:
    """让模型拆题。

    :param topic: 研究课题。
    :return: 子问题列表；未配置 key、网络失败或 JSON 非法时返回 ``None``，
        由调用方回退规则拆题。
    """
    settings = get_settings()
    if not settings.llm_enabled:
        return None
    try:
        async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
            response = await client.post(
                f"{settings.llm_base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                json={
                    "model": settings.llm_model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": PROMPT},
                        {"role": "user", "content": topic},
                    ],
                },
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        data: dict[str, Any] = json.loads(content)
        questions = [str(q).strip() for q in data.get("questions", []) if str(q).strip()]
        return questions[:5] or None
    except Exception as exc:  # noqa: BLE001 - 任何异常都回退规则
        logger.warning("planner.llm_failed", extra={"error": str(exc)})
        return None


async def plan_questions(topic: str) -> list[str]:
    """拆题入口：优先模型，失败回退规则。

    :param topic: 研究课题。
    :return: 至少 3 个子问题；不会返回空列表。
    """
    planned = await llm_plan(topic)
    return planned or rule_plan(topic)
