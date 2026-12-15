"""Agent 循环控制器：决策 → 工具调用 → 观察 → 再决策。

为什么单独成模块
    「这是 Agent」和「这是流水线」的区别只有一个：**下一步做什么，是由上一步的
    观察结果决定的**。这个控制器把这件事显式化：每一轮先问 ``decide(state)``
    要一个动作（或 None 表示收工），调完工具把结果交给 ``observe(state, result)``，
    再进入下一轮。它不含任何业务逻辑，业务方通过 decide/observe 注入。

怎么和现有流程共存
    - 循环只负责「工具层面的下一动作」，不替掉六个节点：检索节点内部用它决定
      抓取批次与深渲染、取证节点内部用它决定补哪道缺口题；
    - 预算守卫与取消（``guard``）每轮调用一次，因此仍受节点级预算与查询级取消约束；
    - 所有轮次的工具调用写进调用方传入的 ``trace``，最终落 ``run_steps.output``。
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.agent.tools import ToolRegistry, ToolResult, maybe_await


@dataclass(slots=True)
class AgentState:
    """一轮循环的状态：控制器读写它，业务方也用它携带上下文。"""

    #: 已执行的轮次（从 1 开始计）。
    round: int = 0
    #: 是否已决策收工。
    done: bool = False
    #: 收工原因：``decided_to_finish`` / ``max_rounds`` / ``guard_stopped``。
    reason: str = ""
    #: 业务侧状态（如已抓 URL、已补题号），由 decide/observe 自由读写。
    data: dict[str, Any] = field(default_factory=dict)


#: 决策函数：返回 ``{"tool": 名, "args": {...}}`` 或 ``None``（收工）。
Decider = Callable[[AgentState], Awaitable[dict[str, Any] | None] | dict[str, Any] | None]
#: 观察函数：拿到工具结果后更新状态（如累计正文页数）。
Observer = Callable[[AgentState, ToolResult], Awaitable[None] | None]
#: 每轮开始前的守卫（预算、取消）；抛异常即停止循环。
Guard = Callable[[], Awaitable[None] | None]


class AgentLoop:
    """受预算与轮次上限约束的决策循环。"""

    def __init__(
        self,
        *,
        name: str,
        registry: ToolRegistry,
        decide: Decider,
        observe: Observer,
        trace: list[dict[str, Any]],
        max_rounds: int = 4,
        guard: Guard | None = None,
    ) -> None:
        self.name = name
        self.registry = registry
        self.decide = decide
        self.observe = observe
        self.trace = trace
        self.max_rounds = max_rounds
        self.guard = guard

    async def run(self, state: AgentState | None = None) -> AgentState:
        """跑完循环。

        :param state: 可传入已带上下文的状态；``None`` 时新建。
        :return: 结束时的状态（含 ``done`` 与 ``reason``）。
        :raises Exception: 守卫抛出的异常（预算/取消）原样上抛，由节点层处理。
        """
        state = state or AgentState()
        metrics = {
            "loop": self.name,
            "rounds": 0,
            "tools": [],
            "ms": 0,
        }
        started = time.perf_counter()
        while not state.done and state.round < self.max_rounds:
            if self.guard is not None:
                try:
                    await maybe_await(self.guard())
                except Exception:
                    state.reason = "guard_stopped"
                    raise
            state.round += 1
            action = await maybe_await(self.decide(state))
            if not action:
                state.done = True
                state.reason = "decided_to_finish"
                break
            result = await self.registry.call(
                str(action["tool"]),
                dict(action.get("args") or {}),
                trace=self.trace,
                round_no=state.round,
            )
            metrics["tools"].append({"round": state.round, "tool": action["tool"], "ok": result.ok})
            # 只统计真正发生的工具调用轮次：最后一轮 decide 返回 None 属于探测，不算一轮
            metrics["rounds"] = len(metrics["tools"])
            await maybe_await(self.observe(state, result))
        if not state.done:
            state.done = True
            state.reason = "max_rounds"
        metrics["ms"] = int((time.perf_counter() - started) * 1000)
        state.data.setdefault("loop_metrics", []).append(metrics)
        return state