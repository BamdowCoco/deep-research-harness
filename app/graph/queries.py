"""检索词规整与来源准入：在抓正文之前把「答不了这个问题的页面」挡掉。

为什么需要
    搜索引擎会把「词典卡片」插进结果页：只要检索词里出现 ``long`` / ``managed`` /
    ``retrieval`` 这类英文常用词，剑桥词典、爱词霸、百度百科词条就会占据首屏。
    这些页面和课题无关，却因为标题里正好有那个词而骗过「是否包含实体词」的粗筛，
    再被字符二元组打出一个不低的分数，最后挤掉真正的一手资料。

    规则分两层，都不依赖具体厂商：
    - 检索词层：查询必须是短语，且带一个来源限定词（官方文档 / 基准 / 定价 / 源码 /
      论文），不允许只写一个通用英文单词；
    - 结果层：查词类页面、以及「标题与摘要几乎不包含检索词」的页面，直接拒绝。

边界
    只做准入判定（返回拒绝原因），不发请求、不写库；调用方负责统计各原因的丢弃数。
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

#: 拉丁文内容词：至少 3 个字符，避免 ``a`` / ``of`` 这类词参与比较。
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9+#.]{2,}")
_CJK_CHAR = re.compile(r"[\u4e00-\u9fff]")

#: 英文虚词：不携带检索意图，参与比较只会稀释覆盖率。
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "are", "was",
        "how", "what", "why", "when", "which", "into", "about", "does", "not",
        "you", "your", "its", "their", "can", "will", "but", "all", "any",
        "best", "better", "most", "more", "less", "than", "such", "use",
    }
)

#: 来源限定词：命中任意一个，说明这条检索词指向「某类资料」而不是模糊主题。
SOURCE_QUALIFIERS: tuple[str, ...] = (
    "official documentation",
    "official docs",
    "documentation",
    "docs",
    "benchmark",
    "pricing",
    "price",
    "github",
    "paper",
    "whitepaper",
    "industry report",
    "market data",
    "analyst",
    "行业报告",
    "市场数据",
    "分析师",
    "spec",
    "官方文档",
    "文档",
    "基准",
    "性能测试",
    "定价",
    "价格",
    "论文",
    "源码",
    "白皮书",
)

#: 查词类页面的 URL 特征（词典卡片、词条页）。
_DICT_URL = re.compile(
    r"(bing\.com/dict|/dict/search|dictionary\.(cambridge|com|cn)|"
    r"iciba\.com/word|koolearn\.com/dict|zdic\.net|dict\.youdao|hanyuguoxue|"
    r"dict\.eudic\.net|baike\.baidu\.com/item/[a-z]{2,}(/\d+)?/?$|"
    r"/word\?w=|/w/[\w-]+/?$)",
    re.IGNORECASE,
)
#: 查词类页面的标题特征。
_DICT_TITLE = re.compile(
    r"(是什么意思|的翻译|音标|读音|词典|汉典|英语单词|Cambridge Dictionary|翻译：)",
    re.IGNORECASE,
)


def latin_terms(text: str) -> set[str]:
    """取文本里的拉丁文内容词（小写、去虚词）。

    :param text: 检索词或页面文本。
    :return: 内容词集合。
    """
    return {
        word.lower()
        for word in _LATIN_WORD.findall(text or "")
        if word.lower() not in _STOPWORDS
    }


def cjk_grams(text: str) -> set[str]:
    """取中文二元组；中文没有空格，用相邻两字做近似。

    :param text: 检索词或页面文本。
    :return: 二元组集合。
    """
    clean = "".join(ch for ch in (text or "") if _CJK_CHAR.match(ch))
    return {clean[i : i + 2] for i in range(len(clean) - 1)}


def query_terms(query: str) -> set[str]:
    """检索词的内容单元：拉丁词 + 中文二元组。

    :param query: 检索词。
    :return: 内容单元集合；空检索词返回空集合。
    """
    return latin_terms(query) | cjk_grams(query)


def is_bare_generic(query: str) -> bool:
    """检索词是否只是「一个通用英文词」——这种查询必然招来词典页。

    :param query: 检索词。
    :return: 不含中文、且拉丁内容词不超过 1 个时返回 True。
    """
    if _CJK_CHAR.search(query or ""):
        return False
    return len(latin_terms(query)) <= 1


def has_source_qualifier(query: str) -> bool:
    """检索词是否带了来源限定词（官方文档 / 基准 / 定价 / 源码…）。

    :param query: 检索词。
    :return: 命中任意限定词返回 True。
    """
    lowered = (query or "").lower()
    return any(word in lowered for word in SOURCE_QUALIFIERS)


def coverage(text: str, query: str) -> float:
    """页面（标题 + 摘要）覆盖了多少检索词。

    两种书写体系**分开算再取高者**：中文课题的检索词往往是「英文实体 + 中文限定词」，
    混在一个分母里，一篇只提到实体的官方文档覆盖率会被稀释到 0.1 而被误杀。

    :param text: 标题与摘要拼成的文本。
    :param query: 当初用来搜它的检索词。
    :return: 0–1；检索词没有内容单元时返回 0。
    """
    latin_ref = latin_terms(query)
    cjk_ref = cjk_grams(query)
    scores = []
    if latin_ref:
        scores.append(len(latin_terms(text) & latin_ref) / len(latin_ref))
    if cjk_ref:
        scores.append(len(cjk_grams(text) & cjk_ref) / len(cjk_ref))
    return max(scores) if scores else 0.0


def _acronyms(query: str) -> set[str]:
    """取检索词里的缩写型实体（RAG / LLM / API / GPT-4 这种）。

    为什么只认缩写：跨语言检索时，中文页面不会出现英文普通词，但产品名与缩写
    一定原样保留。拿它当锚点，既不会误杀中文资料，又能挡住「C 语言 long int」
    这种只共享普通英文词、却和课题无关的页面。

    :param query: 检索词。
    :return: 小写的缩写词集合。
    """
    return {
        word.lower()
        for word in re.findall(r"[A-Za-z][A-Za-z0-9+-]*", query or "")
        if (word.upper() == word and len(word) >= 2) or any(ch.isdigit() for ch in word)
    }


def _same_script(left: str, right: str) -> bool:
    """两段文字是否属于同一书写体系（都有中文，或都没有中文）。

    :param left: 检索词。
    :param right: 页面文本。
    :return: 同一体系返回 True。
    """
    return bool(_CJK_CHAR.search(left or "")) == bool(_CJK_CHAR.search(right or ""))


def _verdict(text: str, query: str) -> str | None:
    """按页面文本判断它与检索词的关系。

    :param text: 标题 + 摘要（或正文）。
    :param query: 当初用来搜它的检索词。
    :return: 拒绝原因；可接受时返回 ``None``。
    """
    anchors = _acronyms(query)
    # 锚点命中是好信号，但不能当成必要条件：官方定价页
    # platform.claude.com/docs/.../pricing 里并没有单独出现「API」，
    # 早前要求锚点必中，把这类页面全丢了——而它们正是最该进来源的。
    # 现在的规则是：锚点命中或词覆盖达标，满足其一即可。
    if anchors and any(anchor in text.lower() for anchor in anchors):
        return None
    if coverage(text, query) >= 0.3:
        return None
    return "off_topic"


#: 外语页面：路径形如 /hu-HU/、/hy-am/、/th-th/、/ko/ 的地区段。
_LOCALE_PATH = re.compile(r"^/([a-z]{2})(?:-([A-Za-z]{2,4}))?/")
#: 非中英文字符：韩文、假名、西里尔、泰文、亚美尼亚文。
_NON_CJK_SCRIPT = re.compile(r"[\uac00-\ud7af\u3040-\u30ff\u0400-\u04ff\u0e00-\u0e7f\u0530-\u058f]")
#: 中文或英文的地区段：这两种保留，其它一律当外语页。
_KEEP_LOCALES = frozenset({"zh", "cn", "en"})


#: 「影响 / 趋势 / 行业」类课题的关键词：这类型面问产业变化，不是价格与参数。
INDUSTRY_TOPIC = re.compile(r"(影响|趋势|格局|冲击|变革|industry|impact|trend)", re.I)
#: 价格与规格类问题：这类问题在「影响类」课题里最多留一条。
_PRICING_QUESTION = re.compile(
    r"(定价|价格|计费|费率|折扣|成本|单价|上下文窗口|参数|规格|"
    r"pricing|price|billing|discount|context window|spec)",
    re.I,
)


def is_industry_topic(topic: str) -> bool:
    """这条课题是不是「产业影响 / 趋势」型。

    :param topic: 研究课题。
    :return: 命中影响类关键词返回 True。
    """
    return bool(INDUSTRY_TOPIC.search(topic or ""))


def is_pricing_question(question: str) -> bool:
    """这个问题问的是不是价格 / 规格。

    :param question: 子问题原句。
    :return: 命中价格或规格词返回 True。
    """
    return bool(_PRICING_QUESTION.search(question or ""))


def is_foreign_page(url: str, title: str, topic: str) -> bool:
    """这条结果是不是「课题语言之外」的页面。

    只看标题不够：`openai.com/hu-HU/…` 的标题是匈牙利语，但 `_NON_CJK_SCRIPT`
    认不出拉丁字母的语言；反过来只看路径又漏掉 `help.openai.com/hy-am/` 这类。
    两条一起判：路径地区段不是中/英，或标题里出现非中英文字符，都算外语页。

    :param url: 命中链接。
    :param title: 命中标题。
    :param topic: 研究课题（用来判断课题语言）。
    :return: 课题以中文为主、而页面明显是外语时返回 True。
    """
    if not _CJK_CHAR.search(topic or ""):
        return False
    match = _LOCALE_PATH.match(urlparse(url or "").path)
    if match and match.group(1).lower() not in _KEEP_LOCALES:
        return True
    return bool(_NON_CJK_SCRIPT.search(title or ""))


#: 检索服务自带分达到该值就直接放行：让搜索引擎的质量判断取代我们的字面覆盖率。
#: 实测覆盖率规则把学术页（标题不含查询词）大量误杀，丢弃率高达 56–68%。
_SCORE_PASS = 1.3


def reject_reason(
    url: str, title: str, snippet: str, query: str, *, score: float | None = None
) -> str | None:
    """判断一条搜索结果能不能进来源池。

    只据已拿到的字段判断（不发请求），所以能在抓正文之前把噪声挡掉。

    判定顺序：查词页一律拒 → 有检索服务自评分且达标就放行 → 再用覆盖率兜底。
    自评分综合了相关性、权威性与时效性，比我们按字面重合算的覆盖率可靠；
    覆盖率只用于没有自评分的通道（如直连 Bing）。

    :param url: 命中链接。
    :param title: 命中标题。
    :param snippet: 命中摘要。
    :param query: 当初用来搜它的检索词。
    :param score: 检索服务自带的质量分（0–3）；``None`` 表示该通道不提供。
    :return: 拒绝原因（``dictionary`` / ``off_topic``）；可接受时返回 ``None``。
    """
    if _DICT_URL.search(url or "") or _DICT_TITLE.search(title or ""):
        return "dictionary"
    if score is not None and score >= _SCORE_PASS:
        return None
    # 域名本身算页面信息：英文查询常常拿到被翻译过标题的官方页
    # （``openai.com`` 的 Business 定价页标题是中文），只比标题会把它判成跑题。
    # 把 host 计入比较后，「这个站就是 OpenAI」这种最可靠的信号不会丢。
    host = urlparse(url or "").netloc
    # 主体名出现在域名里是最硬的信号：查 OpenAI 时 openai.com 就是官网，
    # 哪怕它的标题被翻译成了中文、一个英文词都不剩。域名命中实体直接放行。
    if any(len(term) >= 4 and term in host.lower() for term in latin_terms(query)):
        return None
    return _verdict(f"{title} {snippet} {host}", query)


def page_is_relevant(text: str, query: str) -> bool:
    """抓到正文后复核：标题 + 正文前段是否仍在讲这件事。

    :param text: 标题 + 正文前若干字。
    :param query: 当初用来搜它的检索词。
    :return: 相关返回 True。
    """
    return _verdict(text, query) is None
