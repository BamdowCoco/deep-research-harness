"""预算与取消守卫：纯函数部分（不连库）。"""

from app.graph.budget import (
    BudgetExceeded,
    RunCancelled,
    Usage,
    estimate_tokens,
    evaluate,
    tokens_to_cents,
)


def _usage(**overrides: object) -> Usage:
    base = dict(
        steps=0,
        tokens=0,
        cost_cents=0,
        max_steps=10,
        max_tokens=1000,
        max_cost_cents=100,
        cancel_requested=False,
    )
    base.update(overrides)
    return Usage(**base)  # type: ignore[arg-type]


def test_evaluate_passes_when_within_budget() -> None:
    evaluate(_usage(steps=3, tokens=10, cost_cents=1))


def test_evaluate_stops_before_step_that_would_exceed() -> None:
    # 已用 4 步、上限 4：下一个节点会让步数变 5，必须提前拦住。
    usage = _usage(steps=4, max_steps=4)

    try:
        evaluate(usage)
    except BudgetExceeded as exc:
        assert exc.limit == "steps"
        assert exc.used == 5 and exc.cap == 4
    else:  # pragma: no cover - 失败路径
        raise AssertionError("应当抛出 BudgetExceeded")


def test_evaluate_checks_tokens_and_cost() -> None:
    for field, usage in (
        ("tokens", _usage(tokens=1000)),
        ("cost_cents", _usage(cost_cents=100)),
    ):
        try:
            evaluate(usage)
        except BudgetExceeded as exc:
            assert exc.limit == field
        else:  # pragma: no cover - 失败路径
            raise AssertionError(f"应当因 {field} 抛 BudgetExceeded")


def test_cancel_wins_over_budget() -> None:
    """取消优先：不该用预算文案盖住人的意图。"""
    try:
        evaluate(_usage(steps=99, cancel_requested=True))
    except RunCancelled:
        pass
    else:  # pragma: no cover - 失败路径
        raise AssertionError("应当抛出 RunCancelled")


def test_estimate_tokens_counts_cjk_and_ascii() -> None:
    assert estimate_tokens("量子计算") == 4
    assert estimate_tokens("abcdefgh") == 2
    assert estimate_tokens("") == 0


def test_tokens_to_cents_rounds_up() -> None:
    assert tokens_to_cents(0, cents_per_1k=0.2) == 0
    assert tokens_to_cents(1, cents_per_1k=0.2) == 1
    assert tokens_to_cents(5000, cents_per_1k=0.2) == 1
    assert tokens_to_cents(10_000, cents_per_1k=0.2) == 2