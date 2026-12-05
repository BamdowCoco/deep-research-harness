"""来源准入：词典页、跨语言噪声、跑题页面都要在抓正文之前被挡住。"""

from app.graph.evidence import score_sentence
from app.graph.queries import (
    coverage,
    is_bare_generic,
    page_is_relevant,
    reject_reason,
)


def test_dictionary_card_is_rejected() -> None:
    # Bing 对含 long / managed / retrieval 的查询会插入词典卡片
    assert (
        reject_reason(
            "https://dictionary.cambridge.org/zhs/word/long",
            "LONG中文 (简体)翻译：剑桥词典",
            "long 在英语中的意思…",
            "long context LLM API pricing",
        )
        == "dictionary"
    )
    assert (
        reject_reason(
            "https://www.iciba.com/word?w=retrieval",
            "retrieval是什么意思_retrieval的翻译",
            "爱词霸在线词典",
            "retrieval augmented generation",
        )
        == "dictionary"
    )
    assert (
        reject_reason(
            "https://baike.baidu.com/item/retrieval/12345",
            "retrieval_百度百科",
            "retrieval 是一个英语单词",
            "retrieval augmented generation",
        )
        == "dictionary"
    )


def test_acronym_anchor_blocks_unrelated_english_page() -> None:
    # 检索词里有 RAG / LLM，页面一个都没提到，就是跑题
    assert (
        reject_reason(
            "https://blog.csdn.net/x/85244813",
            "C语言-整数：short、int、long、long long",
            "long long 占 8 个字节",
            "long context LLM API pricing",
        )
        == "off_topic"
    )


def test_official_pricing_page_survives_without_acronym_in_title() -> None:
    # 官方定价页标题里没有单独出现的「API」，早前「锚点必中」会把它丢掉——
    # 而它正是最该进来源的那类页面。
    assert (
        reject_reason(
            "https://platform.claude.com/docs/zh-CN/about-claude/pricing",
            "Pricing - Claude",
            "Anthropic Claude 的 API 定价与缓存计费说明",
            "Anthropic Claude API 定价 缓存 定价页",
        )
        is None
    )


def test_page_with_no_anchor_and_low_coverage_is_dropped() -> None:
    assert (
        reject_reason(
            "https://blog.example.com/random",
            "生活随笔：周末去哪玩",
            "记录一些与工作无关的日常",
            "Qdrant Milvus 索引架构 官方文档",
        )
        == "off_topic"
    )


def test_chinese_page_mentioning_several_query_terms_survives() -> None:
    assert (
        reject_reason(
            "https://docs.example.cn/rag",
            "RAG 长上下文架构对比",
            "RAG 与长上下文（long context）在 architecture 上的取舍",
            "RAG long context architecture comparison",
        )
        is None
    )


def test_same_language_off_topic_page_is_rejected() -> None:
    assert (
        reject_reason(
            "https://baike.baidu.com/item/长",
            "长（汉语文字）_百度百科",
            "汉字，多音字",
            "长上下文 与 RAG 的成本对比 官方文档",
        )
        == "off_topic"
    )


def test_bare_generic_detects_single_english_word() -> None:
    assert is_bare_generic("long")
    assert is_bare_generic("managed  ")
    assert not is_bare_generic("long context LLM")
    assert not is_bare_generic("长上下文")


def test_coverage_ignores_cross_language_noise() -> None:
    # 英文查询对中文页面：中文二元组不参与英文词的比较，覆盖率只反映真实重合
    assert coverage("RAG 检索增强生成 入门", "RAG long context") < 0.5


def test_english_dictionary_page_scores_low_now() -> None:
    """按词比之后，英文词典页不能再靠共享字符片段拿到高分。"""
    dictionary = "retrieval in American English. the act of retrieving something."
    query = "RAG 与长上下文在企业知识库上的取舍"
    assert score_sentence(dictionary, query) == 0.0


def test_page_is_relevant_accepts_on_topic_body() -> None:
    body = "RAG 通过检索外部知识库来增强生成，长上下文模型则把整篇文档塞进窗口。"
    assert page_is_relevant(body, "长上下文 与 RAG 的成本对比")