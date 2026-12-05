"""证据判定：让模型回答「这句话能不能回答这个子问题」。

为什么不再只靠字面重合
    之前用二元组/词重合打分，能挑出「和问题共享几个词」的句子，但挑不出
    「能回答问题」的句子：问「定价档位差异」，抽到的是「模型支持多模态」——
    两者都含「模型」这个词，重合分不低，可它答不了问题。这是证据长期 1/5 的主因。

怎么做
    每个子问题拿到一批候选句（规则先粗筛），一次调用让模型逐句判定能否直接回答、
    以及属于哪类信息（数字/规格/定价/机制/无）。只有「能」的句子进证据池，
    每题最多留 ``max_keep`` 条。判定失败时退回规则结果，不让链路断掉。

边界
    只管「这句能不能回答问题」，不判断真伪；真伪仍由 verifier 的原文定位兜底。
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.core.logging import get_logger
from app.graph.budget import LlmUsage, usage_from_payload

logger = get_logger(__name__)

PROMPT = """你在为一份研究报告筛选证据。给定一个研究问题和若干候选句，逐句判断
「这句话能否直接回答该问题」。

判定标准：
- 能回答 = 句子里含有回答问题所需的事实（数字、规格、定价、明确的机制说明、官方结论）；
- 不能回答 = 只是背景介绍、营销口号、安装步骤、与问题对象无关、或只是重复问题本身。

只输出 JSON：{"items": [{"n": 编号, "ok": true/false, "kind": "数字|规格|定价|机制|背景|无"}]}

要求：
- 每个编号都要给出一项，不要遗漏；
- 宁严勿宽：拿不准就判 false，报告宁可少一条证据，也不要一句答非所问的话。"""


async def judge_sentences(
    question: str,
    sentences: list[str],
    llm: tuple[str, str, str],
    *,
    timeout: float = 60.0,
) -> tuple[list[int], LlmUsage] | None:
    """让模型判断哪些句子能回答问题。

    :param question: 子问题。
    :param sentences: 候选句（按规则分从高到低）。
    :param llm: ``(base_url, api_key, model)``。
    :param timeout: 单次调用超时。
    :return: ``(保留的下标列表 0-based, 用量)``；调用或解析失败返回 ``None``。
    """
    if not sentences or llm is None:
        return None

    listing = "\n".join(f"[{i + 1}] {text[:220]}" for i, text in enumerate(sentences))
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
                        {
                            "role": "user",
                            "content": f"研究问题：{question}\n\n候选句：\n{listing}",
                        },
                    ],
                },
            )
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
        content = payload["choices"][0]["message"]["content"]
        data = json.loads(content)
        usage = usage_from_payload(payload)
    except Exception as exc:  # noqa: BLE001 - 失败就让调用方退回规则结果
        logger.warning("evidence.judge_failed", extra={"error": str(exc)})
        return None

    keep: list[int] = []
    for item in data.get("items") or []:
        if not isinstance(item, dict) or not item.get("ok"):
            continue
        try:
            number = int(item.get("n")) - 1
        except (TypeError, ValueError):
            continue
        if 0 <= number < len(sentences) and number not in keep:
            keep.append(number)
    return sorted(keep), usage