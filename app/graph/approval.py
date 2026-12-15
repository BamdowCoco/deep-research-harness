"""代码执行审批图：``interrupt`` 等人工，批准后才在沙箱里执行。

职责
    给「允许代码执行」的运行加一道人工闸门：图在审批节点挂起，状态落 checkpointer；
    审批接口用 ``Command(resume=...)`` 恢复，批准则执行代码，拒绝则跳过。

为什么单独一张小图
    研究主链路是顺序管线；只有「需要中断再恢复」的环节才值得上图。
    这样 LangGraph 的用途是具体的（可恢复的中断），不是为了用而用。

边界
    图不碰数据库：代码与运行 id 由调用方放进状态；执行结果回传给调用方落库。
"""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agent.builtin import SANDBOX_TOOL, build_sandbox_registry


class ApprovalState(TypedDict, total=False):
    run_id: str
    code: str
    approved: bool
    result: dict[str, Any]


async def approval_node(state: ApprovalState) -> dict[str, Any]:
    """挂起等待人工确认。"""
    decision = interrupt({"type": "sandbox_approval", "code": state.get("code", "")})
    approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)
    return {"approved": approved}


async def execute_node(state: ApprovalState) -> dict[str, Any]:
    """在沙箱里执行代码，结果回传。

    走工具注册表而不是直接 import：沙箱是 Agent 的一件工具，
    审批图与控制器用同一条调用路径（带 schema、统一留痕）。
    """
    registry = build_sandbox_registry()
    result = await registry.call(SANDBOX_TOOL, {"code": state.get("code", "")})
    if not result.ok:
        return {
            "result": {
                "status": "error",
                "stderr": result.error,
                "stdout": "",
                "ms": result.ms,
            }
        }
    return {"result": result.data}


def route_after_approval(state: ApprovalState) -> str:
    return "execute" if state.get("approved") else END


def build_approval_graph(checkpointer: Any = None) -> Any:
    """编译审批图；带 checkpointer 时支持跨请求恢复。"""
    builder = StateGraph(ApprovalState)
    builder.add_node("approval", approval_node)
    builder.add_node("execute", execute_node)
    builder.add_edge(START, "approval")
    builder.add_conditional_edges(
        "approval", route_after_approval, {"execute": "execute", END: END}
    )
    builder.add_edge("execute", END)
    return builder.compile(checkpointer=checkpointer)
