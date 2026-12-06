"""来源重排：让模型判断候选网页是否值得当引用。

职责
    检索回来的页面里混着词典站、国学站、论坛水帖。规则只能按「英文实体词是否出现」粗筛，
    中文查询仍会漏进噪声；这一步用一次模型调用做相关性判定，把明显跑题的挡在写库之前。

为什么值得多花一次调用
    来源进库后会一路影响证据、报告与成本：一条噪声页可能贡献两条证据，挤掉一条真正的官方文档。
    用几百 token 换掉噪声，比事后在报告里解释「资料不足」便宜。

边界
    - 只判断「与课题/问题是否相关」，不判断内容对错；
    - 模型不可用或返回非法 JSON 时返回 ``None``，调用方保留规则过滤的结果；
    - 最多保留 ``max_keep`` 条，避免把上下文撑爆。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from app.core.logging import get_logger
from app.graph.budget import LlmUsage, usage_from_payload

logger = get_logger(__name__)

PROMPT = """判断下列候选来源是否与研究课题直接相关，只输出 JSON：{{"keep": [编号, ...]}}

课题：{topic}
研究问题：
{questions}

候选来源（编号 | 域名 | 标题 | 摘要）：
{candidates}

判定标准：
- 与研究课题或某个研究问题直接相关才保留；
- 词典、古诗词、企业黄页、与主题无关的论坛水帖一律不要；
- 官方文档、技术博客、基准测试、定价页优先保留；
- 最多保留 {max_keep} 条，宁缺勿滥。

只输出 JSON，不要解释。"""


def _format_candidates(candidates: list[dict[str, Any]]) -> str:
    """渲染候选清单；摘要截断，控制提示词体积。"""
    lines = []
    for index, item in enumerate(candidates, 1):
        snippet = str(item.get("snippet") or "").replace("\n", " ")[:120]
        domain = item.get("domain") or ""
        title = str(item.get("title") or "")[:60]
        lines.append(f"{index} | {domain} | {title} | {snippet}")
    return "\n".join(lines)


def parse_keep(payload: str, total: int) -> list[int]:
    """解析模型返回的保留编号（1 基，去重、升序、越界丢弃）。

    :param payload: 模型输出原文。
    :param total: 候选总数，用来剔除越界编号。
    :return: 保留的编号列表；解析失败返回空列表。
    """
    import re

    match = re.search(r"\{.*\}", payload, re.S)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    raw = data.get("keep")
    if not isinstance(raw, list):
        return []
    kept: list[int] = []
    for item in raw:
        try:
            number = int(item)
        except (TypeError, ValueError):
            continue
        if 1 <= number <= total and number not in kept:
            kept.append(number)
    return sorted(kept)


async def rerank_candidates(
    *,
    topic: str,
    questions: list[str],
    candidates: list[dict[str, Any]],
    llm: tuple[str, str, str],
    max_keep: int = 8,
    timeout: float = 60.0,
) -> tuple[list[int], LlmUsage] | None:
    """让模型挑出值得保留的候选来源。

    :param topic: 研究课题。
    :param questions: 研究问题（帮助模型理解「为什么搜这些」）。
    :param candidates: 候选来源，需含 ``title``/``domain``/``snippet``。
    :param llm: ``(base_url, api_key, model)``。
    :param max_keep: 最多保留几条。
    :param timeout: 请求超时（秒）。
    :return: ``(保留的 1 基编号, 用量)``；失败返回 ``None``。
    """
    if not candidates:
        return None

    base_url, api_key, model = llm
    prompt = PROMPT.format(
        topic=topic,
        questions="\n".join(f"- {question}" for question in questions[:6]),
        candidates=_format_candidates(candidates),
        max_keep=min(max_keep, len(candidates)),
    )

    try:
        # 硬超时：httpx 的 timeout 只约束一次读，慢速分块响应能一直往外吐字节，
        # 实测一次重排跑到了 595 秒（把整个 search 节点拖成 649 秒、用户取消也要等它）。
        # 这里给整次调用套一个墙钟上限，到点直接放弃重排、退回规则排序。
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    f"{base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": model,
                        "temperature": 0,
                        "messages": [
                            {"role": "system", "content": "你只输出 JSON。"},
                            {"role": "user", "content": prompt},
                        ],
                    },
                )
                response.raise_for_status()
                payload = response.json()
        content = payload["choices"][0]["message"]["content"]
        usage = usage_from_payload(payload)
    except Exception as exc:  # noqa: BLE001 - 失败就让调用方保留规则结果
        logger.warning("rerank.failed", extra={"error": str(exc)})
        return None

    kept = parse_keep(content, len(candidates))
    if not kept:
        logger.info("rerank.kept_nothing", extra={"candidates": len(candidates)})
        # 返回空列表而不是 None：调用方据此区分「模型认为一条都不该留」与「模型调用失败」，
        # 两者的处理与展示都不同，混成 None 会让日志说错话。
        return [], usage
    return kept, usage
