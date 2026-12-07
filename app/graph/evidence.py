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
_CJK_CHAR = re.compile(r"[\u4e00-\u9fff]")
_LATIN_CHAR = re.compile(r"[A-Za-z]")
#: 代码/表格残片：符号密集、或整行以标记开头，都不是可引用的人话。
_CODE_MARKS = re.compile(r"[=<>{}()\[\]|`$]")
_LINE_MARKER = re.compile(r"^[\s\-*+#>|•·\d.]")


def _is_prose(sentence: str) -> bool:
    """这一行是不是「能引用给人看的人话」。

    为什么需要：网页正文里混着导航、代码块、markdown 表格的残片（``let client = …``、
    ``- P99 ?``、``4.``）。它们字数够、又因为共享几个字而拿到不低的重合分，
    结果是证据里全是碎片，写出来的报告自然没有内容。

    **表格行例外**：``| deepseek-flash | 0.15 | 4.5 |`` 看着像碎片，但它恰恰承载
    定价、规格、配额这类最关键的事实。早前把它一并过滤，代价是「价格页抓到了、
    数字也在，却没进证据」——报告只能写「资料未给出定价」。

    :param sentence: 候选句。
    :return: 像正常句子或像表格数据行返回 True。
    """
    text = sentence.strip()
    if not text:
        return False
    # 表格行：两列以上，且至少一个单元格里有内容
    cells = [cell.strip() for cell in text.strip("|").split("|")]
    if len(cells) >= 2 and any(cells):
        return True
    if _LINE_MARKER.match(text) and not _CJK_CHAR.search(text[:3]):
        return False
    if len(_CODE_MARKS.findall(text)) >= 3:
        return False
    cjk = len(_CJK_CHAR.findall(text))
    latin = len(_LATIN_CHAR.findall(text))
    # 中文至少 10 个汉字（约一个完整短句），英文至少 5 个词，否则多半是标签或残片
    return cjk >= 10 or (cjk == 0 and latin >= 25)


def _expand_tables(text: str) -> str:
    """把表格的每一行与表头拼成一条，避免「0.02 元属于哪个模型」这种丢归属。

    真实失败案例：DeepSeek 定价页第 4 行就是表头 ``| 模型 | | | deepseek-flash | v4-pro |``，
    但按行切成句子后，表头与数据行成了两条互不相关的证据，报告只能写
    「未标明 1 元与 4.5 元对应哪个模型」——资料并不缺，是切句把归属切掉了。

    :param text: 来源正文。
    :return: 表格行替换成「表头 ⏎ 数据行」后的文本。
    """
    lines = text.split("\n")
    out: list[str] = []
    header: str | None = None
    for line in lines:
        stripped = line.strip()
        is_row = stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2
        if not is_row:
            header = None
            out.append(line)
            continue
        cells = stripped.strip("|")
        # 分隔行 |---|---| 只保留表头，不再单独成条
        if set(cells.replace("|", "").strip()) <= set("-: "):
            continue
        if header is None:
            header = stripped
            continue
        out.append(f"{header} ⏎ {stripped}")
    return "\n".join(out)


def split_sentences(text: str) -> list[str]:
    """按中文标点切句，只留像人话、且足够长的片段。

    :param text: 来源正文或摘要。
    :return: 可引用的句子列表。
    """
    expanded = _expand_tables(text or "")
    return [
        chunk.strip()
        for chunk in _SENTENCE_SPLIT.split(expanded)
        if len(chunk.strip()) >= 8 and _is_prose(chunk)
    ]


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


def near_duplicate(a: str, b: str, threshold: float = 0.8) -> bool:
    """两条引文是否互为近重复（同一内容的转载变体）。

    为什么 sha1 指纹不够用：三个转载页 relay 同一份榜单时，引文往往只差开头
    一两个字（「也发布了 / 同日 / 发布的」），精确去重键各不相同。实测盘点题
    「收录了哪些词」的 4 个名额被同一份榜单占了 3 个，报告只能写「资料未列条目」。

    与「冲突检测」（D17/D18）的区别：那里判「是否矛盾」，双向都会错；
    这里只判「是否转载」，阈值高、动作只是保留分数更高的一条——
    误判的最坏结果是少一条重复证据，方向安全。

    :param a: 候选引文。
    :param b: 已保留的引文。
    :param threshold: 二元组 Dice 相似度阈值。
    :return: 相似度达到阈值返回 True。
    """
    ta, tb = query_terms(a), query_terms(b)
    if not ta or not tb:
        return False
    return 2 * len(ta & tb) / (len(ta) + len(tb)) >= threshold
