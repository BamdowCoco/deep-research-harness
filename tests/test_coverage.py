"""提问取舍：没证据的问题不进正文，但必须被告知。"""

from app.graph.coverage import select_answerable


def test_questions_with_enough_evidence_are_kept() -> None:
    kept, dropped = select_answerable(
        ["A", "B"], {"A": (3, 0.25), "B": (2, 0.2)}
    )

    assert kept == ["A", "B"]
    assert dropped == []


def test_question_without_evidence_is_dropped() -> None:
    kept, dropped = select_answerable(["A", "B"], {"A": (2, 0.2), "B": (0, 0.0)})

    assert kept == ["A"]
    assert dropped == ["B"]


def test_single_evidence_is_always_dropped() -> None:
    """哪怕一条证据相关度很高，也只有一条，不足以支撑一节正文。

    曾允许「单条 + 高相关度」进正文，实测写出来全是「资料显示…可能…」，
    读者拿不到答案。现在统一要求至少 min_evidence 条。
    """
    stats = {"弱": (1, 0.1), "强": (1, 0.45)}

    kept, dropped = select_answerable(["弱", "强"], stats)

    assert kept == []
    assert dropped == ["弱", "强"]


def test_thresholds_are_configurable() -> None:
    kept, dropped = select_answerable(
        ["A"], {"A": (1, 0.2)}, min_evidence=1
    )

    assert kept == ["A"]
    assert dropped == []
