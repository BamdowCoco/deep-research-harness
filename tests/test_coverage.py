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


def test_single_weak_evidence_is_dropped_but_strong_one_kept() -> None:
    stats = {"弱": (1, 0.1), "强": (1, 0.45)}

    kept, dropped = select_answerable(["弱", "强"], stats)

    assert kept == ["强"]
    assert dropped == ["弱"]


def test_thresholds_are_configurable() -> None:
    kept, dropped = select_answerable(
        ["A"], {"A": (1, 0.2)}, min_evidence=1
    )

    assert kept == ["A"]
    assert dropped == []
