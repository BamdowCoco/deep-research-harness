"""缺口补搜：让模型针对「缺什么」写检索词，而不是机械追加后缀。

为什么替换掉固定模板
    原来的补搜对任何课题都追加「official documentation / benchmark」——对工业选型题勉强可用，
    对历史、盘点、观念类课题完全是错的方向（服装史该找考古报告与博物馆藏品，不是官方文档）。
    结果是补搜跑满两轮、added 仍为 0，白白花钱。

怎么做
    输入「课题 + 子问题 + 现有证据数 + 已有来源域名 + 这类课题该找的资料类型」，
    让模型给出 3 条换角度的检索词（更具体的对象、更细的颗粒度、或一手材料）。
    失败返回 ``None``，调用方退回原有模板。

边界
    只产出检索词，不发请求、不写库；是否采纳由调用方决定。
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.core.logging import get_logger
from app.graph.budget import LlmUsage, usage_from_payload

logger = get_logger(__name__)

PROMPT = """你在为一个研究缺口设计补检索词。信息如下：
课题：{topic}
子问题：{question}
该问题目前只有 {count} 条可用证据。
这类课题该找的资料类型：{source_types}
已经抓到过的域名：{domains}

请给出 3 条**换角度**的检索词，要求：
- 每条 2–8 个词，带资料类型限定词（如 论文 / 档案 / 博物馆藏品 / 榜单 /
  官方名录 / 行业报告 / 访谈）；
- 不要重复已有域名覆盖的方向；换更具体的对象、更细的颗粒度，或换一手材料；
- 中文课题写中文检索词，专有名词保留原文；
- 只输出 JSON：{{"queries": ["...", "...", "..."]}}"""


async def gap_queries(
    *,
    topic: str,
    question: str,
    count: int,
    source_types: list[str],
    domains: list[str],
    llm: tuple[str, str, str],
    timeout: float = 45.0,
) -> tuple[list[str], LlmUsage] | None:
    """让模型为某个缺口问题写补检索词。

    :param topic: 研究课题。
    :param question: 证据不足的子问题。
    :param count: 当前证据条数。
    :param source_types: 画像声明的资料类型。
    :param domains: 已有来源域名（用于避开重复方向）。
    :param llm: ``(base_url, api_key, model)``。
    :param timeout: 单次调用超时。
    :return: ``(检索词列表, 用量)``；失败返回 ``None``。
    """
    base_url, api_key, model = llm
    prompt = PROMPT.format(
        topic=topic,
        question=question,
        count=count,
        source_types="、".join(source_types) or "公开资料",
        domains="、".join(domains[:12]) or "（暂无）",
    )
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
                        {"role": "system", "content": "你只输出 JSON。"},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
        data = json.loads(payload["choices"][0]["message"]["content"])
        usage = usage_from_payload(payload)
    except Exception as exc:  # noqa: BLE001 - 失败就退回原模板
        logger.warning("gap.queries_failed", extra={"error": str(exc)})
        return None

    queries = [
        str(item).strip()
        for item in data.get("queries") or []
        if isinstance(item, str) and str(item).strip()
    ]
    return (queries[:4], usage) if queries else None