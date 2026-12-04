"""报告写作：把证据交给模型成文，规则版兜底。

职责
    - 以「研究问题 + 编号证据」为输入，让模型写一份有结构的报告；
    - 解析模型用到的引用编号，把它映射回证据行；
    - 模型不可用、超时、输出为空时，退回规则版 ``build_report()``。

为什么必须让模型来写
    规则版只能把证据原句按相关度堆在一起，读起来像摘录，**不会回答研究问题**。
    真正要的是「针对每个问题给出判断，并标注依据」——这需要模型组织语言，
    但依据仍必须是给定的证据，不能自由发挥。

边界
    - 模型只负责组织与判断，事实来源只能是传入的证据；
    - 引用编号由我们分配，模型只能引用已有编号，不能自造；
    - 校验仍由 verifier 做「引用句是否在原文里」，与谁写的无关。
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.core.logging import get_logger

logger = get_logger(__name__)

_MAX_EVIDENCES = 24
_QUOTE_CHARS = 220

PROMPT = """你是资深研究助理，请根据下面给定的资料写一份中文研究报告。

硬性要求：
1. 第一段用 2–3 句直接回答研究课题，不要寒暄、不要复述题目。
2. 然后按「研究问题」逐条作答，每个问题一个二级标题，标题就用问题原文（## + 问题）。
3. 内容需要对比（成本、性能、方案差异）时，使用 Markdown 表格；表格单元格不超过 20 字。
4. 关键结论用 **加粗** 标出，但每段最多一处。
5. 每条事实性结论后必须紧跟引用编号，形如 [1]；编号只能取下面资料里给出的编号。
6. 资料不足以回答某个问题时，写「现有资料不足以回答」，不要编造。
7. 全文 600–1000 字，不要输出代码块。

研究课题：{topic}

研究问题：
{questions}

资料（每条：[编号] 摘录 —— 来源标题 url）：
{evidences}

现在直接输出 Markdown 报告正文，不要解释你的写作过程。"""


def _format_evidences(evidences: list[dict[str, Any]]) -> str:
    """把证据渲染成提示词里的编号清单。"""
    lines = []
    for item in evidences:
        quote = str(item["quote"]).replace("\n", " ")[:_QUOTE_CHARS]
        lines.append(f"[{item['n']}] {quote} —— {item.get('title') or ''} {item.get('url') or ''}")
    return "\n".join(lines)


def parse_used_citations(markdown: str) -> list[int]:
    """取出正文里用到的引用编号（去重、升序）。"""
    numbers = {int(m) for m in re.findall(r"\[(\d{1,2})\]", markdown)}
    return sorted(numbers)


def strip_fence(markdown: str) -> str:
    """去掉模型偶尔包在外面的 ``` 代码块。"""
    text = markdown.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


async def llm_write_report(
    *,
    topic: str,
    questions: list[str],
    evidences: list[dict[str, Any]],
    llm: tuple[str, str, str],
    timeout: float = 90.0,
) -> tuple[str, list[int]] | None:
    """让模型写报告。

    :param topic: 研究课题。
    :param questions: 子问题列表。
    :param evidences: 带编号的证据，需含 ``n/quote/title/url``。
    :param llm: ``(base_url, api_key, model)``。
    :param timeout: 请求超时（秒），写作比拆题慢，给得多一些。
    :return: ``(markdown, 用到的编号)``；失败返回 ``None`` 由调用方兜底。
    """
    if not evidences:
        return None

    base_url, api_key, model = llm
    prompt = PROMPT.format(
        topic=topic,
        questions="\n".join(f"{i + 1}. {q}" for i, q in enumerate(questions)),
        evidences=_format_evidences(evidences[:_MAX_EVIDENCES]),
    )

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "temperature": 0.3,
                    "messages": [
                        {"role": "system", "content": "你只输出 Markdown 报告正文。"},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            response.raise_for_status()
            payload = response.json()
        content = payload["choices"][0]["message"]["content"]
    except Exception as exc:  # noqa: BLE001 - 任何失败都回退规则版
        logger.warning("writer.llm_failed", extra={"error": str(exc)})
        return None

    markdown = strip_fence(content)
    if len(markdown) < 80:
        logger.warning("writer.too_short", extra={"length": len(markdown)})
        return None

    used = [n for n in parse_used_citations(markdown) if 1 <= n <= len(evidences)]
    return markdown, used


def build_prompt_preview(topic: str, questions: list[str], evidences: list[dict[str, Any]]) -> str:
    """调试用：返回实际发给模型的提示词（不含密钥）。"""
    return PROMPT.format(
        topic=topic,
        questions="\n".join(f"{i + 1}. {q}" for i, q in enumerate(questions)),
        evidences=_format_evidences(evidences[:_MAX_EVIDENCES]),
    )


def dump_evidences(rows: list[dict[str, Any]]) -> str:
    """调试用：把证据列表序列化成可读 JSON。"""
    return json.dumps(rows, ensure_ascii=False, indent=2)