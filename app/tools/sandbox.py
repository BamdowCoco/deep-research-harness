"""代码执行沙箱客户端。

职责
    把一段代码送进沙箱执行，返回结构化结果（ok / blocked / timeout / error）。

为什么分 local 与 docker 两种模式
    - ``docker``：无网络、只读根、非 root、限额，是真正的隔离；
    - ``local``：直接跑 ``sandbox/runner.py``，只保留 AST 白名单与超时，
      用于本地调试与单测（Windows 上没有容器也能跑）。

边界
    - 客户端不判断代码是否安全，安全由 runner 的 AST 检查与容器参数负责；
    - 容器不可用时返回 ``error``，不阻塞上层；是否降级由调用方决定。
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import get_settings

RUNNER_PATH = Path(__file__).resolve().parents[2] / "sandbox" / "runner.py"


@dataclass(slots=True)
class SandboxResult:
    status: str
    stdout: str = ""
    stderr: str = ""
    reason: str = ""
    ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "reason": self.reason,
            "ms": self.ms,
        }


def _command(mode: str, image: str) -> list[str]:
    if mode == "docker":
        return [
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--memory",
            "256m",
            "--cpus",
            "0.5",
            "--pids-limit",
            "64",
            "--read-only",
            "--tmpfs",
            "/tmp:size=16m",
            "--user",
            "10001",
            image,
        ]
    return [sys.executable, str(RUNNER_PATH)]


async def execute_code(code: str, *, timeout_seconds: int | None = None) -> SandboxResult:
    """执行一段 Python 代码。

    :param code: 待执行代码，最长 20000 字符（runner 会再检查）。
    :param timeout_seconds: 外层超时，默认取配置。
    :return: ``SandboxResult``；状态为 ``ok/blocked/timeout/error`` 之一。
    """
    settings = get_settings()
    timeout = timeout_seconds or settings.sandbox_timeout_seconds
    command = _command(settings.sandbox_mode, settings.sandbox_image)
    payload = json.dumps(
        {"code": code, "timeout": timeout, "memory_mb": 256}, ensure_ascii=False
    ).encode("utf-8")

    started = time.perf_counter()
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(payload), timeout=timeout + 5
            )
        except TimeoutError:
            process.kill()
            return SandboxResult("timeout", reason=f"超过 {timeout}s", ms=_elapsed(started))
    except FileNotFoundError as exc:
        return SandboxResult("error", reason=f"沙箱不可用：{exc}", ms=_elapsed(started))

    elapsed = _elapsed(started)
    if process.returncode != 0:
        return SandboxResult(
            "error",
            stderr=(stderr or b"").decode("utf-8", "replace")[:2000],
            reason=f"退出码 {process.returncode}",
            ms=elapsed,
        )

    try:
        data = json.loads((stdout or b"{}").decode("utf-8", "replace"))
    except json.JSONDecodeError:
        return SandboxResult("error", reason="沙箱输出不是 JSON", ms=elapsed)

    return SandboxResult(
        status=data.get("status", "error"),
        stdout=data.get("stdout", ""),
        stderr=data.get("stderr", ""),
        reason=data.get("reason", ""),
        ms=elapsed,
    )


def _elapsed(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
