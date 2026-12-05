"""证据抽取：把来源正文切成句子，按与课题的相关性挑出可引用的原句。

为什么先用规则而不是模型
    证据的第一步是「可定位」，不是「更聪明」：规则打分可复现、零成本，
    也便于给模型版做 baseline。模型打分留到 W2 后半段做对比。

边界
    只做句子级抽取与打分，不做跨来源冲突判定；冲突在 ``evidence_judge`` 节点里
    按关键词对立处理。
"""

from __future__ import annotations

import hashlib
import re

from app.graph.queries import query_terms

_SENTENCE_SPLIT = re.compile(r"[。！？!?；;\n]+")
#: 带数字的句子优先：成本、规格、配额这类问题，答案几乎都长在数字上。
_HAS_NUMBER = re.compile(r"\d")
_NUMBER_BONUS = 0.15


def split_sentences(text: str) -> list[str]:
    """按中文标点切句，过滤过短片段。

    :param text: 来源正文或摘要。
    :return: 长度 ≥ 8 的句子列表。
    """
    return [s.strip() for s in _SENTENCE_SPLIT.split(text or "") if len(s.strip()) >= 8]


def score_sentence(sentence: str, query: str) -> float:
    """计算句子与课题的重合度：拉丁文按词比，中文按二元组比。

    为什么不能统一用字符二元组：中文没有空格，二元组是合理的近似；但一篇英文长页
    和任何英文查询都共享大量 ``re`` / ``et`` / ``ti`` 这种片段，结果是词典页也能
    拿到高分，把真正的技术文档挤下去。按词比较才能反映「说的是不是同一件事」。

    :param sentence: 候选句。
    :param query: 课题或子问题。
    :return: 0–1 的分数；课题没有可比内容时返回 0。
    """
    q = query_terms(query)
    if not q:
        return 0.0
    return min(1.0, len(query_terms(sentence) & q) / len(q))


def extract_quotes(
    text: str, query: str, *, limit: int = 2, min_score: float = 0.05
) -> list[tuple[str, float]]:
    """从来源里挑可引用句。

    :param text: 来源正文或摘要。
    :param query: 课题或子问题。
    :param limit: 每个来源最多保留几句。
    :param min_score: 低于该分数视为无关。
    :return: ``(句子, 分数)`` 列表，按分数降序、去重。
    """
    scored = []
    for sentence in split_sentences(text):
        score = score_sentence(sentence, query)
        if _HAS_NUMBER.search(sentence):
            score = min(1.0, score + _NUMBER_BONUS)
        scored.append((sentence, score))
    kept: list[tuple[str, float]] = []
    seen: set[str] = set()
    for sentence, score in sorted(scored, key=lambda x: x[1], reverse=True):
        if score < min_score:
            break
        key = dedup_key(sentence)
        if key in seen:
            continue
        seen.add(key)
        kept.append((sentence, round(score, 4)))
        if len(kept) >= limit:
            break
    return kept


def dedup_key(sentence: str) -> str:
    """句子级去重键：同一句话在多个来源出现只保留一条证据。"""
    return hashlib.sha1(sentence.strip().encode("utf-8")).hexdigest()[:32]
