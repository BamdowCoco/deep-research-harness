"""冲突检测：两条机械信号（数字不一致 / 表述相反）要能复算。"""

from app.graph.conflicts import (
    detect_conflicts,
    has_negation,
    numbers_in,
    numeric_conflict,
    similarity,
)


def _ev(quote: str, *, source_id: int = 1, question: str = "q1", n: int = 1) -> dict:
    return {"n": n, "quote": quote, "source_id": source_id, "question": question}


def test_similarity_ignores_word_order() -> None:
    assert similarity("Qdrant 内存占用更低", "内存占用 Qdrant 更低") > 0.6
    assert similarity("完全无关的话题", "另一件毫不相干的事") < 0.3


def test_numbers_extract_value_and_unit() -> None:
    assert numbers_in("内存占用约 60%") == {"60%"}
    assert "1.5gb" in numbers_in("占用 1.5GB")
    assert numbers_in("没有数字") == set()


def test_negation_detected() -> None:
    assert has_negation("这个方案不支持多租户") is True
    assert has_negation("这个方案支持多租户") is False


def test_number_conflict_detected() -> None:
    items = [
        _ev("Qdrant 的内存占用约为 Milvus 的 60%", source_id=1),
        _ev("Qdrant 的内存占用约为 Milvus 的 80%", source_id=2),
    ]

    conflicts = detect_conflicts(items)

    assert len(conflicts) == 1
    assert conflicts[0]["type"] == "number"


def test_same_numbers_are_not_conflict() -> None:
    items = [
        _ev("Qdrant 的内存占用约为 Milvus 的 60%", source_id=1),
        _ev("实测 Qdrant 内存占用约为 Milvus 的 60%", source_id=2),
    ]

    assert detect_conflicts(items) == []


def test_polarity_conflict_detected() -> None:
    items = [
        _ev("Milvus 支持多租户隔离", source_id=1),
        _ev("Milvus 不支持多租户隔离", source_id=2),
    ]

    conflicts = detect_conflicts(items)

    assert len(conflicts) == 1
    assert conflicts[0]["type"] == "polarity"


def test_same_source_is_ignored() -> None:
    items = [
        _ev("Qdrant 内存占用约为 Milvus 的 60%", source_id=7),
        _ev("Qdrant 内存占用约为 Milvus 的 80%", source_id=7),
    ]

    assert detect_conflicts(items) == []


def test_different_questions_are_ignored() -> None:
    items = [
        _ev("部署成本约 300 美元", source_id=1, question="成本"),
        _ev("部署成本约 900 美元", source_id=2, question="性能"),
    ]

    assert detect_conflicts(items) == []


def test_unrelated_quotes_are_ignored() -> None:
    items = [
        _ev("Qdrant 是 Rust 写的单二进制服务", source_id=1),
        _ev("今天北京天气晴朗适合出门", source_id=2),
    ]

    assert detect_conflicts(items) == []


def test_conflicts_are_capped() -> None:
    items = []
    for index in range(20):
        items.append(_ev(f"内存占用约为 60% 的情况 {index}", source_id=index, question="q1"))
        items.append(_ev(f"内存占用约为 80% 的情况 {index}", source_id=100 + index, question="q1"))

    conflicts = detect_conflicts(items)

    assert 0 < len(conflicts) <= 6


def test_very_long_quotes_are_skipped() -> None:
    """整段/整表被当成一句时（超长），不参与冲突比较。"""
    long_text = "内存占用约为 60% " * 40
    items = [
        _ev(long_text, source_id=1),
        _ev("内存占用约为 80%", source_id=2),
    ]

    assert detect_conflicts(items) == []


def test_display_quotes_are_truncated() -> None:
    items = [
        _ev("Qdrant 内存占用约为 Milvus 的 60%，" + "补充说明" * 20, source_id=1),
        _ev("Qdrant 内存占用约为 Milvus 的 80%，" + "补充说明" * 20, source_id=2),
    ]

    conflicts = detect_conflicts(items)

    assert conflicts
    assert len(conflicts[0]["quote_a"]) <= 150


def test_numbers_with_different_units_are_not_conflict() -> None:
    """4-5 万（量级）与 1（编号）不是同一个维度，不算矛盾。"""
    assert numeric_conflict("GPU 版可压榨 4-5 万 QPS", "1. Qdrant 部署说明") is False
    assert numeric_conflict("内存占用约 60%", "内存占用约 80%") is True
    assert numeric_conflict("月费约 300 美元", "月费约 900 美元") is True


def test_short_fragments_are_skipped() -> None:
    items = [
        _ev("1. Qdrant 部署", source_id=1),
        _ev("1. Milvus 部署", source_id=2),
    ]

    assert detect_conflicts(items) == []
