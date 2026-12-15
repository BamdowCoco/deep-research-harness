"""成本计量与预算熔断（纯函数，不依赖数据库/网络）。"""

from types import SimpleNamespace

import pytest

from app.agent.cost import (
    FETCH_CENTS_PER_CALL,
    PRICE_SOURCE,
    SANDBOX_CENTS_PER_SECOND,
    SEARCH_CENTS_PER_CALL,
    CostLedger,
    check_cost_circuit,
    flush_tool_cost,
    get_ledger,
)
from app.graph.budget import BudgetExceeded


def _run(used: int = 0, limit: int = 100) -> SimpleNamespace:
    return SimpleNamespace(used_cost_cents=used, budget_max_cost_cents=limit)


def test_unit_prices_come_from_official_pricing() -> None:
    # 5 元/千次 = 0.005 元/次 = 0.5 分/次；来源与查证日期必须写进账本
    assert SEARCH_CENTS_PER_CALL == 0.5
    assert FETCH_CENTS_PER_CALL == 0.5
    assert SANDBOX_CENTS_PER_SECOND is None  # 官网未公布，待实测
    assert "api-docs.deepseek.com" in PRICE_SOURCE
    assert "2026-12-15" in PRICE_SOURCE


def test_ledger_accumulates_and_reports_source() -> None:
    ledger = CostLedger()
    ledger.record_search(26)
    ledger.record_fetch(2)
    ledger.record_sandbox(1500)
    ledger.llm_cents = 14

    detail = ledger.as_dict()
    assert detail["search_calls"] == 26
    assert detail["search_cents"] == 13.0
    assert detail["fetch_calls"] == 2
    assert detail["fetch_cents"] == 1.0
    assert detail["tool_cents"] == 14.0
    assert detail["sandbox_ms"] == 1500
    assert detail["sandbox_cents"] is None
    assert detail["price_source"] == PRICE_SOURCE


def test_flush_adds_only_the_delta() -> None:
    run = _run(used=10)
    ledger = get_ledger(run)
    ledger.record_search(4)  # 2 分

    flush_tool_cost(run)
    assert run.used_cost_cents == 12

    # 再入账一次不应重复加同一笔
    flush_tool_cost(run)
    assert run.used_cost_cents == 12

    ledger.record_search(2)  # 新增 1 分
    flush_tool_cost(run)
    assert run.used_cost_cents == 13


def test_circuit_breaker_uses_run_budget_limit() -> None:
    run = _run(used=98, limit=100)
    get_ledger(run).record_search(5)  # 2.5 分，未入账

    with pytest.raises(BudgetExceeded):
        check_cost_circuit(run)


def test_circuit_breaker_allows_under_limit() -> None:
    run = _run(used=10, limit=100)
    get_ledger(run).record_search(2)

    check_cost_circuit(run)  # 不抛异常即通过


def test_circuit_breaker_no_limit_means_no_block() -> None:
    run = _run(used=999, limit=0)
    get_ledger(run).record_search(10)

    check_cost_circuit(run)

def test_refresh_cost_includes_tool_fees() -> None:
    """费用重算必须把工具费并进去，否则下一次模型调用会把它覆盖掉。"""
    from app.services.runs import _refresh_cost

    run = SimpleNamespace(
        used_prompt_tokens=0,
        used_completion_tokens=0,
        used_cache_hit_tokens=0,
        used_cost_cents=0,
        budget_max_cost_cents=500,
    )
    get_ledger(run).record_search(20)  # 10 分
    get_ledger(run).record_fetch(4)    # 2 分

    total = _refresh_cost(run)

    assert total == 12
    assert run.used_cost_cents == 12
