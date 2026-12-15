"""成本计量与预算熔断：把「只记 LLM token」扩成「LLM + 工具调用」。

为什么需要
    之前 `_bill()` 只把 LLM token 折算成分记进 `run.used_cost_cents`，
    而每个任务要发 26–29 次检索、若干次网页抓取——**工具费完全没算**。
    结果是预算守卫看着没超，实际花掉的钱是记录值的两倍上下。

口径（含来源与查证日期，写进 :data:`PRICE_SOURCE`）
    - 文字 / 图片搜索：5 元/千次 → 0.5 分/次；
    - 网页抓取：5 元/千次 → 0.5 分/次；
    - 代码沙箱：**待实测**——官方「工具 API 定价」页未公布代码执行单价，
      本项目沙箱是本地容器，暂不计费（不估值）。
    来源：DeepSeek 官方「工具 API 定价」https://api-docs.deepseek.com/zh-cn/news/news261113/
    （页面标注 2026-11-12），查证日期 2026-12-15。

怎么和现有流程共存
    - 计量记在 `run` 的临时属性上（``get_ledger``），节点结束时 ``flush_tool_cost``
      把「尚未入账」的工具费累加进 ``run.used_cost_cents``，因此原有预算守卫、
      `budget_exhausted` 终态、报表都复用它，不需要改数据库结构；
    - 熔断 ``check_cost_circuit`` 用 **运行级预算上限**（``run.budget_max_cost_cents``）
      作为阈值：已入账费用 + 尚未入账的工具费 ≥ 上限即抛 ``BudgetExceeded``，
      由现有执行层落 ``budget_exhausted`` 终态并保留已产出的报告。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from app.graph.budget import BudgetExceeded

#: 价格来源（写进成本明细，便于面试/审计时追）。
PRICE_SOURCE = (
    "DeepSeek 工具 API 定价 https://api-docs.deepseek.com/zh-cn/news/news261113/"
    "（页面标注 2026-11-12），查证日期 2026-12-15"
)

#: 检索每次的费用（分）：5 元/千次 = 0.005 元/次 = 0.5 分/次。
SEARCH_CENTS_PER_CALL = 0.5
#: 网页抓取每次的费用（分）：同为 5 元/千次。
FETCH_CENTS_PER_CALL = 0.5
#: 代码沙箱：官方未公布单价，待实测（不计费、不估值）。
SANDBOX_CENTS_PER_SECOND: float | None = None


@dataclass(slots=True)
class CostLedger:
    """一次运行的计量账本（工具侧），LLM 侧仍由 ``_bill`` 记入 run。"""

    llm_cents: int = 0
    search_calls: int = 0
    fetch_calls: int = 0
    sandbox_ms: int = 0
    #: 已累加进 ``run.used_cost_cents`` 的工具费（分），用于只增量入账。
    flushed_cents: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def search_cents(self) -> float:
        """检索费（分）。"""
        return self.search_calls * SEARCH_CENTS_PER_CALL

    @property
    def fetch_cents(self) -> float:
        """网页抓取费（分）。"""
        return self.fetch_calls * FETCH_CENTS_PER_CALL

    @property
    def tool_cents(self) -> float:
        """工具费合计（分）；沙箱未计价，不并入。"""
        return self.search_cents + self.fetch_cents

    @property
    def unflushed_cents(self) -> float:
        """尚未写进 ``run.used_cost_cents`` 的工具费。"""
        return max(0.0, self.tool_cents - self.flushed_cents)

    def record_search(self, calls: int = 1) -> None:
        """记一次（或多次）检索调用。"""
        self.search_calls += max(0, calls)

    def record_fetch(self, calls: int = 1) -> None:
        """记一次（或多次）网页抓取调用。"""
        self.fetch_calls += max(0, calls)

    def record_sandbox(self, ms: int) -> None:
        """记一段沙箱执行时长（当前不计费，仅留档）。"""
        self.sandbox_ms += max(0, ms)

    def as_dict(self) -> dict[str, Any]:
        """给步骤输出/前端用的成本明细。"""
        return {
            "llm_cents": self.llm_cents,
            "search_calls": self.search_calls,
            "search_cents": round(self.search_cents, 2),
            "fetch_calls": self.fetch_calls,
            "fetch_cents": round(self.fetch_cents, 2),
            "sandbox_ms": self.sandbox_ms,
            "sandbox_cents": None if SANDBOX_CENTS_PER_SECOND is None else 0,
            "tool_cents": round(self.tool_cents, 2),
            "price_source": PRICE_SOURCE,
            "notes": list(self.notes),
        }


def get_ledger(run: Any) -> CostLedger:
    """取（或创建）本次运行的账本。

    :param run: 运行对象；账本挂在它的临时属性上，不落库、不改表结构。
    :return: 成本账本。
    """
    ledger = getattr(run, "_cost_ledger", None)
    if ledger is None:
        ledger = CostLedger()
        run._cost_ledger = ledger
    return ledger


def flush_tool_cost(run: Any) -> float:
    """把「尚未入账」的工具费累加进 ``run.used_cost_cents``。

    :param run: 运行对象。
    :return: 本次新增入账的分（可能为 0）。
    """
    ledger = get_ledger(run)
    pending = ledger.unflushed_cents
    if pending <= 0:
        return 0.0
    run.used_cost_cents = int(run.used_cost_cents) + int(math.ceil(pending))
    ledger.flushed_cents = ledger.tool_cents
    return pending


def check_cost_circuit(run: Any) -> None:
    """预算熔断：已入账 + 未入账的工具费触及运行上限就停。

    触发后抛 :class:`BudgetExceeded`，由执行层落 ``budget_exhausted`` 终态，
    已产出的报告保留（与原有预算守卫同一语义）。

    :param run: 运行对象。
    :raises BudgetExceeded: 费用达到或超过 ``run.budget_max_cost_cents``。
    """
    ledger = get_ledger(run)
    projected = float(run.used_cost_cents) + ledger.unflushed_cents
    limit = float(getattr(run, "budget_max_cost_cents", 0) or 0)
    if limit > 0 and projected >= limit:
        ledger.notes.append(
            f"熔断：预计 {projected:.1f} 分 ≥ 上限 {limit:.0f} 分"
            f"（搜索 {ledger.search_calls} 次、抓取 {ledger.fetch_calls} 次）"
        )
        raise BudgetExceeded("cost_cents", int(projected), int(limit))