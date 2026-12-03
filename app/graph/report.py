"""报告生成与引用校验。

职责
    把证据拼成带编号引用的 Markdown，并逐条检查「引用句是否真的出现在原文里」。

为什么先做规则版
    写作可以交给模型，但**引用是否成立**必须是机械校验：同一个检查器既能给规则版
    打分，也能给模型版打分，才有可比性。

边界
    只检查引用句与来源文本的包含关系，不判断结论对错；冲突检测仍在证据节点。
"""

from __future__ import annotations

from typing import Any


def build_report(
    *, topic: str, questions: list[str], evidences: list[dict[str, Any]]
) -> tuple[str, list[dict[str, Any]]]:
    """按相关度取证据，生成带 ``[n]`` 引用的报告。

    :param topic: 研究课题。
    :param questions: 子问题，写进报告开头便于读者判断覆盖范围。
    :param evidences: 证据字典列表，需含 ``quote/url/title/source_id/relevance``。
    :return: ``(markdown, citations)``；证据为空时返回一份说明性短报告。
    """
    ranked = sorted(evidences, key=lambda e: e.get("relevance", 0), reverse=True)[:5]
    citations: list[dict[str, Any]] = [
        {
            "n": index + 1,
            "quote": item["quote"],
            "url": item["url"],
            "title": item.get("title", ""),
            "source_id": item["source_id"],
        }
        for index, item in enumerate(ranked)
    ]

    lines = [f"# {topic}", ""]
    lines.append("## 研究问题")
    lines.extend(f"- {q}" for q in questions)
    lines.append("")

    if not citations:
        lines.append("## 结论\n\n暂未抽取到可用证据，建议扩大检索范围后重跑。")
        return "\n".join(lines), []

    lines.append("## 结论")
    for citation in citations[:3]:
        lines.append(f"- {citation['quote']} [{citation['n']}]")
    lines.append("")

    lines.append("## 证据清单")
    for citation in citations:
        lines.append(
            f"{citation['n']}. {citation['quote']} — {citation['title']} <{citation['url']}>"
        )

    return "\n".join(lines), citations


def verify_citations(
    citations: list[dict[str, Any]], source_texts: dict[int, str]
) -> tuple[float, list[dict[str, Any]]]:
    """校验每条引用是否能在对应来源文本中定位。

    :param citations: ``build_report`` 产出的引用列表。
    :param source_texts: ``source_id -> 原文``。
    :return: ``(可核查率, 失败引用列表)``；空引用视为 0。
    """
    if not citations:
        return 0.0, []

    ok = 0
    failures: list[dict[str, Any]] = []
    for citation in citations:
        text = source_texts.get(citation["source_id"], "")
        quote = citation["quote"]
        if quote and (quote in text or quote[:40] in text):
            ok += 1
        else:
            failures.append(citation)

    return round(ok / len(citations), 4), failures
