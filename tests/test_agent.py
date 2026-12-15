"""工具注册表与 Agent 循环的单元测试（不碰网络与数据库）。"""

import asyncio

from app.agent import AgentLoop, AgentState, ToolRegistry, ToolResult, ToolSpec


def _registry(calls: list[str]) -> ToolRegistry:
    registry = ToolRegistry()

    async def echo(args: dict) -> ToolResult:
        calls.append(str(args.get("value")))
        return ToolResult(
            ok=True,
            data=args.get("value"),
            meta={"summary": f"echo {args.get('value')}"},
        )

    registry.register(
        ToolSpec(
            name="echo",
            description="回显入参",
            input_schema={
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
            },
            handler=echo,
            cost_note="测试用，不计费",
        )
    )
    return registry


def test_registry_exposes_schema_and_records_trace() -> None:
    calls: list[str] = []
    registry = _registry(calls)
    trace: list[dict] = []

    result = asyncio.run(registry.call("echo", {"value": "hi"}, trace=trace, round_no=2))

    assert result.ok and result.data == "hi"
    assert registry.schemas()[0]["name"] == "echo"
    assert registry.schemas()[0]["input_schema"]["required"] == ["value"]
    assert trace == [
        {
            "round": 2,
            "tool": "echo",
            "args": {"value": "hi"},
            "ok": True,
            "ms": trace[0]["ms"],
            "summary": "echo hi",
        }
    ]


def test_registry_rejects_missing_required_arg() -> None:
    registry = _registry([])

    result = asyncio.run(registry.call("echo", {}))

    assert not result.ok
    assert "缺少必填参数" in result.error


def test_registry_catches_handler_exception() -> None:
    registry = ToolRegistry()

    async def boom(_args: dict) -> ToolResult:
        raise RuntimeError("炸了")

    registry.register(
        ToolSpec(name="boom", description="", input_schema={"type": "object"}, handler=boom)
    )

    result = asyncio.run(registry.call("boom"))

    assert not result.ok
    assert "RuntimeError" in result.error


def test_loop_runs_decide_call_observe_until_finish() -> None:
    calls: list[str] = []
    trace: list[dict] = []
    observed: list[str] = []
    registry = _registry(calls)

    def decide(state: AgentState) -> dict | None:
        # 循环在每轮开始前自增 round，所以第 1、2 轮分别是 round=1、2
        if state.round >= 3:
            return None  # 观察两轮后收工
        return {"tool": "echo", "args": {"value": f"r{state.round}"}}

    def observe(state: AgentState, result: ToolResult) -> None:
        observed.append(str(result.data))

    loop = AgentLoop(
        name="test",
        registry=registry,
        decide=decide,
        observe=observe,
        trace=trace,
        max_rounds=5,
    )
    state = asyncio.run(loop.run())

    assert state.done and state.reason == "decided_to_finish"
    assert calls == ["r1", "r2"]
    assert observed == ["r1", "r2"]
    assert [item["round"] for item in trace] == [1, 2]
    assert state.data["loop_metrics"][0]["rounds"] == 2


def test_loop_stops_at_max_rounds() -> None:
    calls: list[str] = []
    registry = _registry(calls)

    loop = AgentLoop(
        name="spin",
        registry=registry,
        decide=lambda _state: {"tool": "echo", "args": {"value": "x"}},
        observe=lambda _state, _result: None,
        trace=[],
        max_rounds=3,
    )
    state = asyncio.run(loop.run())

    assert state.round == 3
    assert state.reason == "max_rounds"
    assert len(calls) == 3


def test_loop_guard_exception_propagates() -> None:
    registry = _registry([])

    def guard() -> None:
        raise RuntimeError("预算不足")

    loop = AgentLoop(
        name="guarded",
        registry=registry,
        decide=lambda _state: {"tool": "echo", "args": {"value": "x"}},
        observe=lambda _state, _result: None,
        trace=[],
        guard=guard,
    )

    try:
        asyncio.run(loop.run())
    except RuntimeError as exc:
        assert "预算不足" in str(exc)
    else:  # pragma: no cover - 守卫必须生效
        raise AssertionError("守卫异常应当上抛")

def test_fetch_loop_decisions_follow_observations() -> None:
    """抓取循环的决策：先抓 → 观察正文 → 决定深渲染 → 渲染过就收工。"""
    from app.services.runs import next_fetch_action

    targets = ["https://a/1", "https://b/2"]
    # 第 1 轮：抓全部
    first = next_fetch_action(
        round_no=1, rendered=False, targets=targets, fetched={},
        can_render=True, thin_chars=500,
    )
    assert first == {"tool": "fetch.pages", "args": {"urls": targets}}

    # 第 2 轮：观察到两页都没抓到正文 → 深渲染前 4 条
    second = next_fetch_action(
        round_no=2, rendered=False, targets=targets,
        fetched={"https://a/1": "", "https://b/2": ""},
        can_render=True, thin_chars=500,
    )
    assert second == {"tool": "fetch.render", "args": {"urls": targets}}

    # 第 3 轮：已经渲染过 → 收工，不重复消耗
    third = next_fetch_action(
        round_no=3, rendered=True, targets=targets, fetched={},
        can_render=True, thin_chars=500,
    )
    assert third is None

    # 正文都够长时，第 2 轮就收工
    healthy = next_fetch_action(
        round_no=2, rendered=False, targets=targets,
        fetched={"https://a/1": "x" * 900, "https://b/2": "y" * 900},
        can_render=True, thin_chars=500,
    )
    assert healthy is None

    # 没有渲染能力时不做深渲染
    no_key = next_fetch_action(
        round_no=2, rendered=False, targets=targets, fetched={},
        can_render=False, thin_chars=500,
    )
    assert no_key is None
