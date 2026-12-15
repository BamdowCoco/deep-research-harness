"""Agent 工具注册表：把检索、抓取、代码沙箱统一成「带 schema 的工具」。

为什么要有这一层
    之前的六个节点是**写死的阶段**：检索节点只会检索、抓取写在同一函数里，
    工具与调用方耦合在 `_stage_*` 里。对面试官来说这是 ETL 流水线，不是 Agent。
    真正的 Agent 需要三件事：工具自描述（schema）、统一调用（含超时/计费/留痕）、
    以及「调用结果可被上层观察并影响下一步决策」。

怎么设计
    - :class:`ToolSpec` 描述一个工具：名字、给模型/控制器的说明、入参 JSON Schema、
      执行函数；
    - :class:`ToolRegistry` 只负责「注册 + 调用 + 记录 trace」，不碰数据库：
      每次调用的 入参摘要、耗时、成败 追加到调用方传进来的 ``trace`` 列表，
      由调用方写进 ``run_steps.output``（这样注册表可以单测，不依赖 DB）；
    - 工具失败不抛给上层，统一返回 ``ok=False``，由控制器决定重试或放弃。

边界
    注册表不判断工具是否安全（沙箱安全由 AST 白名单与容器参数负责），
    也不做重试策略（重试属于循环控制器的决策）。
"""

from __future__ import annotations

import inspect
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

#: 工具执行函数签名：``async (args: dict) -> ToolResult``。
ToolHandler = Callable[[dict[str, Any]], Awaitable["ToolResult"]]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """一个可被 Agent 调用的工具。

    :param name: 工具名（如 ``search`` / ``fetch.pages``）。
    :param description: 给控制器（或未来给模型）看的用途说明。
    :param input_schema: 入参 JSON Schema 子集：type/properties/required。
    :param handler: 异步执行函数。
    :param cost_note: 计费口径说明（如「按次计费」），只作文档用途。
    """

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    cost_note: str = ""

    def as_dict(self) -> dict[str, Any]:
        """返回可序列化的工具声明（用于写进 trace 或暴露给前端）。"""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "cost_note": self.cost_note,
        }


@dataclass(slots=True)
class ToolResult:
    """一次工具调用的结果。

    :param ok: 是否成功。
    :param data: 成功时的返回值。
    :param meta: 附加信息（如抓到几页、耗时说明）。
    :param error: 失败原因。
    :param ms: 调用耗时（毫秒），由注册表填写。
    """

    ok: bool
    data: Any = None
    meta: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    ms: int = 0

    def summary(self) -> str:
        """给 trace 用的一句话摘要。"""
        if not self.ok:
            return f"失败：{self.error}"
        if "summary" in self.meta:
            return str(self.meta["summary"])
        return f"ok（{self.ms}ms）"


class ToolRegistry:
    """工具的注册表与统一调用入口。"""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        """注册一个工具；同名覆盖（便于测试注入假实现）。"""
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        """按名取工具。

        :raises KeyError: 工具未注册。
        """
        if name not in self._tools:
            raise KeyError(f"未注册的工具：{name}")
        return self._tools[name]

    def schemas(self) -> list[dict[str, Any]]:
        """列出所有工具的声明（Agent 的「工具清单」）。"""
        return [spec.as_dict() for spec in self._tools.values()]

    async def call(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        trace: list[dict[str, Any]] | None = None,
        round_no: int = 0,
    ) -> ToolResult:
        """调用一个工具并把这次调用记进 trace。

        :param name: 工具名。
        :param args: 入参（会做必填校验）。
        :param trace: 调用方持有的 trace 列表；传了就追加一条记录。
        :param round_no: 属于循环的第几轮，便于把 trace 对齐到决策。
        :return: 工具结果；工具内部异常会被捕获成 ``ok=False``。
        """
        span_start = time.perf_counter()
        spec = self.get(name)
        args = args or {}
        missing = [
            key for key in spec.input_schema.get("required", []) if key not in args
        ]
        if missing:
            result = ToolResult(ok=False, error=f"缺少必填参数：{', '.join(missing)}")
        else:
            try:
                result = await spec.handler(args)
            except Exception as exc:  # noqa: BLE001 - 工具失败不应打断循环
                result = ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}")
        result.ms = int((time.perf_counter() - span_start) * 1000)
        if trace is not None:
            trace.append(
                {
                    "round": round_no,
                    "tool": name,
                    "args": _digest_args(args),
                    "ok": result.ok,
                    "ms": result.ms,
                    "summary": result.summary(),
                }
            )
        return result


def _digest_args(args: dict[str, Any]) -> dict[str, Any]:
    """把入参压成可写进 trace 的摘要（列表只留条数与前两项）。"""
    digest: dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, list):
            digest[key] = {
                "count": len(value),
                "sample": [str(item)[:80] for item in value[:2]],
            }
        else:
            digest[key] = str(value)[:120]
    return digest


async def maybe_await(value: Any) -> Any:
    """兼容同步/异步的决策函数（测试里常用同步 lambda）。"""
    if inspect.isawaitable(value):
        return await value
    return value