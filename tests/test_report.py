"""报告生成与引用校验。"""

from app.graph.report import build_report, verify_citations


def _evidence(quote: str, source_id: int = 1, relevance: float = 0.5) -> dict:
    return {
        "quote": quote,
        "url": f"https://example.com/{source_id}",
        "title": "示例来源",
        "source_id": source_id,
        "relevance": relevance,
    }


def test_build_report_orders_by_relevance_and_numbers_citations() -> None:
    markdown, citations = build_report(
        topic="向量库选型",
        questions=["成本如何"],
        evidences=[_evidence("低相关句子", 1, 0.1), _evidence("高相关句子", 2, 0.9)],
    )

    assert citations[0]["n"] == 1
    assert citations[0]["quote"] == "高相关句子"
    assert "[1]" in markdown


def test_build_report_handles_no_evidence() -> None:
    markdown, citations = build_report(topic="空课题", questions=[], evidences=[])

    assert citations == []
    assert "暂未抽取到可用证据" in markdown


def test_verify_citations_detects_missing_quote() -> None:
    citations = [
        {"n": 1, "quote": "这句话在原文里", "url": "u", "title": "t", "source_id": 1},
        {"n": 2, "quote": "这句话不在原文里", "url": "u", "title": "t", "source_id": 2},
    ]

    ratio, failures = verify_citations(
        citations, {1: "这句话在原文里，前后还有别的字", 2: "完全无关的内容"}
    )

    assert ratio == 0.5
    assert failures[0]["n"] == 2
