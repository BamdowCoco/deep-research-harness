"""冲突检测：标出「来源说法打架」。

职责
    在一组证据里找**互相矛盾**的两条，输出可解释的冲突对（哪两句、什么类型、重合度多少）。

为什么只用两类机械信号
    1. **数字不一致**：两句话主题高度相似，但抽出来的数值不同（`60%` vs `80%`）；
    2. **极性相反**：主题相似，但一方带否定词（不/未/无法/不能/没有/并非），另一方没有。

    冲突判定要能复算、能解释。用模型判「这两句矛盾吗」既不可复现，也说不清依据哪个词；
    这里宁可漏报（只标高相似 + 明确信号的对），也不让一堆误报淹没报告。

边界
    - 只比较**同一子问题下、不同来源**的证据；同一来源自相矛盾不在本步处理；
    - 数字只抽「数值 + 单位」粗粒度，不做单位换算（`1GB` 与 `1024MB` 会被判成不同）；
    - 相似度用字符二元组重合率，对同义改写不敏感——这是已知漏报来源。
"""

from __future__ import annotations

import re
from typing import Any

#: 主题相似度下限：低于它的两条句子不算在讲同一件事，不比较。
_SIMILARITY_THRESHOLD = 0.55
#: 太短的片段（标题碎片、列表序号）不参与比较。
_MIN_QUOTE_CHARS = 12
#: 一次最多报几对冲突：再多读者也看不过来。
_MAX_CONFLICTS = 6
#: 超过这个长度的「句子」不是句子（多半是整段或整张表被当成一句），不参与比较。
_MAX_QUOTE_CHARS = 400
#: 写进报告时截断到这里，避免一节冲突占掉半页。
_DISPLAY_CHARS = 150

_NUMBER = re.compile(
    r"(\d+(?:\.\d+)?)\s*(%|百分比|万|亿|千|GB|TB|MB|ms|毫秒|秒|美元|元|¥|CU|核|QPS)?",
    re.IGNORECASE,
)
#: 只认「否定一个主张」的说法；单独的「不」太容易误伤（不后悔 / 不同 / 不少）。
_NEGATION = re.compile(r"(不支持|不具备|不提供|不推荐|不适合|不可用|无法|不能|没有|并非|做不到)")
#: 极性冲突要求更高的相似度：同一句话只差一个否定词才算，避免「都在讲向量库」就算矛盾。
_POLARITY_THRESHOLD = 0.7


def _bigrams(text: str) -> set[str]:
    """去掉空白后的字符二元组集合，用来粗粒度判断「是不是在讲同一件事」。"""
    clean = re.sub(r"\s+", "", text or "")
    return {clean[i : i + 2] for i in range(len(clean) - 1)}


def similarity(left: str, right: str) -> float:
    """两句的相似度：交集 / 较短句的片段数。

    :param left: 句子 A。
    :param right: 句子 B。
    :return: 0–1；空句返回 0。
    """
    a, b = _bigrams(left), _bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def numbers_in(text: str) -> set[str]:
    """抽出句子里的「数值 + 单位」，用于比较是否矛盾。"""
    found: set[str] = set()
    for value, unit in _NUMBER.findall(text or ""):
        found.add(f"{value}{unit or ''}".lower())
    return found


def numbers_by_unit(text: str) -> dict[str, set[str]]:
    """按单位归组的数值：``{'%': {'60'}, 'GB': {'1.5'}}``。

    只有**同一单位**的数值不同才算矛盾：``4-5 万`` 与 ``1.`` 单位不同，
    它们是两个维度，不该被判成「说法打架」。
    """
    grouped: dict[str, set[str]] = {}
    for value, unit in _NUMBER.findall(text or ""):
        # 没有单位的数字（序号、列表编号）不参与比较：它们最容易制造假冲突
        if not unit:
            continue
        grouped.setdefault(unit.lower(), set()).add(value)
    return grouped


def numeric_conflict(left: str, right: str) -> bool:
    """两句是否在「同一个单位」上给出了不同数值。"""
    a, b = numbers_by_unit(left), numbers_by_unit(right)
    common = set(a) & set(b)
    return any(a[unit] != b[unit] for unit in common)


def has_negation(text: str) -> bool:
    """句子是否带否定词。"""
    return bool(_NEGATION.search(text or ""))


def detect_conflicts(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """找互相矛盾的证据对。

    :param items: 证据列表，每条需含 ``quote`` / ``source_id`` / ``question``；
        若带 ``n``（写作时的编号）会原样带进结果，方便报告引用。
    :return: 冲突列表，每项 ``{a, b, type, similarity, question, quote_a, quote_b}``；
        ``a``/``b`` 是证据在列表里的下标。
    """
    conflicts: list[dict[str, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            first, second = items[i], items[j]
            # 同一来源之间的差异不算「来源冲突」
            if first.get("source_id") == second.get("source_id"):
                continue
            if (first.get("question") or "") != (second.get("question") or ""):
                continue

            quote_a = str(first.get("quote") or "")
            quote_b = str(second.get("quote") or "")
            # 长文本常常是「整段被当成一句」：抽句失败时（比如 PDF/无中文标点）
            # 整页会变成一个 quote，这类条目参与比较只会制造噪声
            if len(quote_a) > _MAX_QUOTE_CHARS or len(quote_b) > _MAX_QUOTE_CHARS:
                continue
            if len(quote_a) < _MIN_QUOTE_CHARS or len(quote_b) < _MIN_QUOTE_CHARS:
                continue
            score = similarity(quote_a, quote_b)
            if score < _SIMILARITY_THRESHOLD:
                continue

            kind = ""
            if numeric_conflict(quote_a, quote_b):
                kind = "number"
            elif (
                has_negation(quote_a) != has_negation(quote_b)
                and score >= _POLARITY_THRESHOLD
            ):
                kind = "polarity"
            if not kind:
                continue

            pair = (i, j)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            conflicts.append(
                {
                    "a": i,
                    "b": j,
                    "type": kind,
                    "similarity": round(score, 3),
                    "question": first.get("question") or "",
                    "quote_a": quote_a[:_DISPLAY_CHARS],
                    "quote_b": quote_b[:_DISPLAY_CHARS],
                }
            )
            if len(conflicts) >= _MAX_CONFLICTS:
                return conflicts

    return conflicts