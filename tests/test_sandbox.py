"""沙箱客户端：正常执行、危险代码拦截、语法错误。"""

import pytest

from app.core.config import Settings
from app.tools import sandbox as sandbox_module


def _force_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sandbox_module, "get_settings", lambda: Settings(sandbox_mode="local"))


@pytest.mark.asyncio
async def test_run_simple_code(monkeypatch: pytest.MonkeyPatch) -> None:
    _force_local(monkeypatch)

    result = await sandbox_module.execute_code("print(sum(range(10)))")

    assert result.status == "ok"
    assert result.stdout.strip() == "45"


@pytest.mark.asyncio
async def test_block_os_import(monkeypatch: pytest.MonkeyPatch) -> None:
    _force_local(monkeypatch)

    result = await sandbox_module.execute_code("import os\nprint(os.getcwd())")

    assert result.status == "blocked"
    assert "os" in result.reason


@pytest.mark.asyncio
async def test_block_file_open(monkeypatch: pytest.MonkeyPatch) -> None:
    _force_local(monkeypatch)

    result = await sandbox_module.execute_code("print(open('/etc/passwd').read())")

    assert result.status == "blocked"
