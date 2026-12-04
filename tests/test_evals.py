"""评测汇总：指标口径要能脱离数据库复算。"""

from app.services.evals import _percentile, summarize


def _row(**overrides: object) -> dict:
    base = {
        "id": "q01",
        "cat": "factoid",
        "topic": "t",
        "run_id": "r",
        "status": "completed",
        "elapsed_ms": 100,
        "steps": 5,
        "sources": 9,
        "evidence": 9,
        "citations": 5,
        "verified_ratio": 1.0,
        "cost_cents": 0,
        "tokens": 0,
        "meets_expectation": True,
    }
    base.update(overrides)
    return base


def test_summarize_counts_only_completed_for_verifiable() -> None:
    rows = [
        _row(id="q01", verified_ratio=1.0),
        _row(id="q02", verified_ratio=0.5),
        _row(id="q03", status="budget_exhausted", verified_ratio=0.0, citations=0),
    ]

    summary = summarize(rows)

    assert summary["total"] == 3
    assert summary["completed"] == 2
    assert summary["completion_rate"] == round(2 / 3, 4)
    # 可核查率只统计跑完的题，未完成的不拉低它
    assert summary["verified_ratio_mean"] == 0.75
    assert summary["citations_mean"] == round((5 + 5 + 0) / 3, 2)


def test_summarize_groups_by_category() -> None:
    rows = [_row(cat="factoid"), _row(cat="sparse", status="failed", meets_expectation=False)]

    by_cat = summarize(rows)["by_category"]

    assert by_cat["factoid"]["completed"] == 1
    assert by_cat["sparse"] == {"total": 1, "completed": 0, "citations": 5}


def test_percentile_uses_nearest_rank() -> None:
    values = [10, 20, 30, 40, 50]

    assert _percentile(values, 50) == 30
    assert _percentile(values, 95) == 50
    assert _percentile([], 95) == 0


def test_summarize_empty_suite_does_not_divide_by_zero() -> None:
    summary = summarize([])

    assert summary["total"] == 0
    assert summary["completion_rate"] == 0.0
    assert summary["expectation_rate"] == 0.0