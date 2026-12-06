"""提问取舍：只答「问得到东西」的问题。

职责
    按每个问题手里的证据量与最高相关度，决定它进不进正文。

为什么要有这一步
    拆题由模型自由发挥时，会问出「2024–2025 年 TCO 实测数据」这类公开资料根本没有的问题。
    硬答只能写成「资料确认了 X 的存在，但没有 Y」——读者读到的是废话，还会以为系统在敷衍。
    与其把没有答案的问题写进正文，不如**不写**，并在报告末尾明说「哪一问没答」。

边界
    - 只看证据量与相关度，不判断「答得好不好」；
    - 阈值是经验值：两条证据，或一条但相关度足够高（0.3），才算答得动；
    - 被裁掉的问题必须告知读者，不能静默消失。
"""

from __future__ import annotations

#: 至少这么多条证据，才算「答得动」。
MIN_EVIDENCE = 2
#: 只有一条证据时，相关度要达到这个分数才留下。
WEAK_BUT_OK_SCORE = 0.3
#: 多条证据里必须有一条达到这个相关度，否则视为「凑数证据」。
#: 理由：审计里出现过「5 条证据、3 条是别的厂商和代码片段」仍被判答得动的情况——
#: 光数条数会被垃圾证据骗过去。
STRONG_EVIDENCE_SCORE = 0.18


def select_answerable(
    questions: list[str],
    stats: dict[str, tuple[int, float]],
    *,
    min_evidence: int = MIN_EVIDENCE,
    weak_score: float = WEAK_BUT_OK_SCORE,
    strong_score: float = STRONG_EVIDENCE_SCORE,
) -> tuple[list[str], list[str]]:
    """按证据量与最强证据的相关度，把问题分成「写进正文」与「资料不足」。

    :param questions: 拆出来的问题（保持原顺序）。
    :param stats: ``问题 -> (证据条数, 最高相关度)``。
    :param min_evidence: 至少几条证据才算答得动。
    :param weak_score: 只有一条证据时，允许留下的最低相关度。
    :param strong_score: 多条证据时，最高相关度必须达到的线。
    :return: ``(保留的问题, 被裁掉的问题)``。
    """
    kept: list[str] = []
    dropped: list[str] = []
    for question in questions:
        count, best = stats.get(question, (0, 0.0))
        # 只按「有足够多、且够强」的证据保留。
        # 曾经允许「单条证据 + 高相关度」也进正文，实测观感很差：
        # 一条孤证撑起一节，写出来全是「资料显示…可能…」，读者等于没拿到答案。
        # 宁可把问题裁掉并在文末说明，也不要把半张答案当成答案。
        if count >= min_evidence and best >= strong_score:
            kept.append(question)
        else:
            dropped.append(question)
    return kept, dropped