"""内置工具：把代码沙箱注册成标准工具。

为什么单独放这里
    沙箱原本是审批图里直接 ``import execute_code`` 硬调用。注册成工具后，
    「工具清单」是完整的三件（检索 / 抓取 / 沙箱），审批图与未来的控制器
    都通过注册表调用，换实现或加工具不需要改调用方。
"""

from __future__ import annotations

from typing import Any

from app.agent.tools import ToolRegistry, ToolResult, ToolSpec
from app.tools.sandbox import execute_code

#: 沙箱工具名。
SANDBOX_TOOL = "sandbox.run"


async def _run_sandbox(args: dict[str, Any]) -> ToolResult:
    """执行一段代码：``args["code"]`` 为源码字符串。"""
    code = str(args.get("code") or "")
    result = await execute_code(code)
    return ToolResult(
        ok=result.status not in {"error"},
        data=result.as_dict(),
        meta={"summary": f"沙箱执行 {result.status}（{result.ms}ms）", "status": result.status},
    )


def sandbox_tool_spec() -> ToolSpec:
    """沙箱工具的声明。"""
    return ToolSpec(
        name=SANDBOX_TOOL,
        description="在隔离沙箱里执行 Python 代码（无网络、只读根、非 root、限资源）",
        input_schema={
            "type": "object",
            "properties": {"code": {"type": "string"}},
            "required": ["code"],
        },
        handler=_run_sandbox,
        cost_note="本地容器执行，不计模型费用",
    )


def build_sandbox_registry() -> ToolRegistry:
    """只含沙箱工具的最小注册表（审批图用它）。"""
    registry = ToolRegistry()
    registry.register(sandbox_tool_spec())
    return registry