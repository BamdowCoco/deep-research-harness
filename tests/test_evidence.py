"""证据抽取：切句、打分、去重与上限。"""

from app.graph.evidence import (
    dedup_key,
    extract_quotes,
    near_duplicate,
    score_sentence,
    split_sentences,
)


def test_split_sentences_filters_short_fragments() -> None:
    sentences = split_sentences("短句。这是一条足够长的证据句子。还有一条也不短的句子。")

    assert "短句" not in sentences
    assert len(sentences) == 2


def test_score_prefers_related_sentence() -> None:
    query = "向量数据库 成本"
    related = score_sentence("Qdrant 的向量数据库成本低于 Milvus", query)
    unrelated = score_sentence("今天天气不错适合出门散步", query)

    assert related > unrelated


def test_extract_quotes_dedups_and_limits() -> None:
    text = "向量数据库成本主要来自内存。向量数据库成本主要来自内存。向量数据库成本还包括运维人力。"
    quotes = extract_quotes(text, "向量数据库成本", limit=2)

    assert len(quotes) == 2
    assert quotes[0][1] >= quotes[1][1]
    assert len({dedup_key(q) for q, _ in quotes}) == 2


def test_extract_quotes_returns_empty_for_irrelevant_text() -> None:
    assert extract_quotes("今天天气不错适合出门散步", "向量数据库成本") == []


def test_near_duplicate_catches_repost_variants() -> None:
    # 转载页 relay 同一份榜单，quote 只差开头几个词——sha1 指纹防不住，Dice 能
    a = "国家语言资源监测与研究中心也发布了2025年度十大网络流行语：DeepSeek、敬自己一杯、村咖"
    b = "同日，国家语言资源监测与研究中心发布了2025年度十大网络流行语：DeepSeek、敬自己一杯、村咖"

    assert near_duplicate(a, b)


def test_near_duplicate_keeps_distinct_facts() -> None:
    a = "国家语言资源监测与研究中心发布的十大网络流行语包括DeepSeek、敬自己一杯、村咖"
    b = "《语言文字周报》十大网络流行语为主理人、邪修、魔丸与灵珠、高雅人士"

    assert not near_duplicate(a, b)
