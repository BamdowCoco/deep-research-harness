"""沙箱内执行器：读 stdin 的 JSON，做 AST 检查后执行，输出结构化结果。

设计约束：
- 只信任“能通过白名单”的代码；不确定就拒绝，不尝试修补；
- 资源限制用 rlimit（Linux），Windows 本地调试时没有 rlimit，降级为只做超时；
- 输出截断，避免把大对象塞回主进程。

单独运行时（非容器）仅用于本地调试，**真正的隔离靠容器参数**（见 Dockerfile）。
"""

from __future__ import annotations

import ast
import io
import json
import signal
import sys
import traceback
from contextlib import redirect_stdout
from typing import Any

BANNED_IMPORTS = {
    "os",
    "sys",
    "subprocess",
    "socket",
    "shutil",
    "pathlib",
    "glob",
    "multiprocessing",
    "threading",
    "ctypes",
    "importlib",
    "builtins",
    "tempfile",
    "pickle",
    "requests",
    "httpx",
    "urllib",
}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "open", "input", "breakpoint"}
MAX_CODE_CHARS = 20000
MAX_OUTPUT_CHARS = 8000


class PolicyError(Exception):
    """代码触碰安全策略时抛出，调用方据此返回 blocked。"""


def check_code(code: str) -> None:
    """静态检查：导入与危险调用白名单。不解析运行期字符串，挡住大部分误用。"""
    if len(code) > MAX_CODE_CHARS:
        raise PolicyError(f"代码超过 {MAX_CODE_CHARS} 字符")

    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in BANNED_IMPORTS:
                    raise PolicyError(f"禁止导入 {root}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in BANNED_IMPORTS:
                raise PolicyError(f"禁止导入 {root}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BANNED_CALLS:
                raise PolicyError(f"禁止调用 {node.func.id}")
        elif isinstance(node, ast.Attribute):
            if node.attr in {"__globals__", "__subclasses__", "__class__"}:
                raise PolicyError("禁止访问 dunder 属性")


def _limit_resources(memory_mb: int) -> None:
    try:
        import resource

        limit = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    except Exception:  # noqa: BLE001 - Windows 调试时没有 resource
        pass


def _alarm(seconds: int) -> None:
    def handler(_signum: int, _frame: Any) -> None:
        raise TimeoutError(f"执行超过 {seconds}s")

    try:
        signal.signal(signal.SIGALRM, handler)
        signal.alarm(seconds)
    except (AttributeError, ValueError):
        pass  # Windows


def run(code: str, timeout: int, memory_mb: int) -> dict[str, Any]:
    try:
        check_code(code)
    except PolicyError as exc:
        return {"status": "blocked", "reason": str(exc)}
    except SyntaxError as exc:
        return {"status": "error", "stderr": f"语法错误：{exc.msg}"}

    _limit_resources(memory_mb)
    _alarm(timeout)

    buffer = io.StringIO()
    scope: dict[str, Any] = {}
    try:
        with redirect_stdout(buffer):
            exec(compile(code, "<sandbox>", "exec"), scope)  # noqa: S102 - 沙箱内受控执行
    except TimeoutError as exc:
        return {"status": "timeout", "reason": str(exc)}
    except Exception:  # noqa: BLE001
        return {"status": "error", "stderr": traceback.format_exc(limit=3)[-MAX_OUTPUT_CHARS:]}
    finally:
        try:
            signal.alarm(0)
        except (AttributeError, ValueError):
            pass

    return {
        "status": "ok",
        "stdout": buffer.getvalue()[:MAX_OUTPUT_CHARS],
        "vars": {
            key: repr(value)[:200] for key, value in scope.items() if not key.startswith("__")
        },
    }


def main() -> None:
    payload = json.load(sys.stdin)
    code = str(payload.get("code", ""))
    timeout = int(payload.get("timeout", 10))
    memory_mb = int(payload.get("memory_mb", 256))
    json.dump(run(code, timeout, memory_mb), sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
