"""运行时设置：模型 API、检索源与调试模式。

职责
    - 读写单行配置 ``app_settings``；
    - 提供厂商预设（base_url + 默认模型），省去用户手抄；
    - 测一次连接，让「配好了但用不了」当场暴露；
    - 给执行层一个统一判断：这次运行到底能不能调模型。

为什么必须有这一层
    没有模型 key 时拆题会静默回退规则版，跑出来的东西看起来「正常」，但用户以为在用模型。
    所以要么明确配置、要么明确打开调试模式，不允许「以为在用」。

边界
    - 不加密存储：本地私有化部署，库只有自己人可见；对外只返回掩码；
    - 不做多租户：这是「这台部署怎么调」，不是每人一份配置；
    - 测试只打 ``/models``，不通再给一条明确的错因，不替用户猜。

厂商预置的 base_url 来源见 ``docs/记录/API厂商预设.md``。
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.db.models import AppSetting

#: 厂商预设。base_url 一律到版本段为止（OpenAI 兼容协议），模型名只给一个能跑通的默认值。
PRESETS: list[dict[str, str]] = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "note": "国内直连，OpenAI 兼容",
    },
    {
        "id": "moonshot",
        "name": "月之暗面 Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "note": "国内直连，长上下文",
    },
    {
        "id": "zhipu",
        "name": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
        "note": "版本段是 /v4，不是 /v1",
    },
    {
        "id": "dashscope",
        "name": "阿里通义千问",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "note": "走兼容模式端点",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen2.5-7B-Instruct",
        "note": "聚合多家开源模型",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-4o-mini",
        "note": "一个 key 通多家，模型名带厂商前缀",
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "note": "需要代理",
    },
    {
        "id": "ollama",
        "name": "本地 Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "note": "本机跑，不需要 key",
    },
    {
        "id": "custom",
        "name": "自定义",
        "base_url": "",
        "model": "",
        "note": "任何 OpenAI 兼容网关",
    },
]


def mask_key(key: str | None) -> str:
    """只回显尾部四位，够确认「填的是哪把 key」，又不泄露。

    短 key 整把打码：尾部四位对 8 位以内的字符串等于泄漏了大半。
    """
    if not key:
        return ""
    return f"****{key[-4:]}" if len(key) > 8 else "****"


def is_llm_ready(row: AppSetting) -> bool:
    """模型链路是否可用：地址、模型、密钥三样齐全。

    Ollama 这类本地服务可以没有 key，所以只要求 ``base_url`` 与 ``model``。
    """
    if not row.llm_base_url or not row.llm_model:
        return False
    local = "127.0.0.1" in row.llm_base_url or "localhost" in row.llm_base_url
    return bool(row.llm_api_key) or local


async def get_row(session: AsyncSession) -> AppSetting:
    """取配置行，没有就建一个空行（单行表，``id=1``）。

    :param session: 数据库会话。
    :return: :class:`AppSetting` 实例。
    """
    row = await session.get(AppSetting, 1)
    if row is None:
        row = AppSetting(id=1, search_provider="mock", debug_mode=False)
        session.add(row)
        await session.commit()
        await session.refresh(row)
    return row


async def public_view(session: AsyncSession) -> dict[str, Any]:
    """给前端看的配置：密钥只回掩码，附带预设与「能不能跑」的判断。"""
    row = await get_row(session)
    return {
        "provider": row.llm_provider or "",
        "base_url": row.llm_base_url or "",
        "model": row.llm_model or "",
        "api_key_masked": mask_key(row.llm_api_key),
        "has_api_key": bool(row.llm_api_key),
        "verified_at": row.llm_verified_at.isoformat() if row.llm_verified_at else None,
        "verify_error": row.llm_verify_error,
        "search_provider": row.search_provider or "mock",
        "search_api_key_masked": mask_key(row.search_api_key),
        "has_search_api_key": bool(row.search_api_key),
        "debug_mode": bool(row.debug_mode),
        "llm_ready": is_llm_ready(row),
        "can_run": bool(row.debug_mode) or is_llm_ready(row),
        "presets": PRESETS,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def update(
    session: AsyncSession,
    *,
    provider: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    debug_mode: bool | None = None,
    search_provider: str | None = None,
    search_api_key: str | None = None,
) -> dict[str, Any]:
    """保存配置。传 ``api_key=""`` 表示清空；不传则保持原值。

    :return: :func:`public_view` 的结果。
    """
    row = await get_row(session)
    if provider is not None:
        row.llm_provider = provider
    if base_url is not None:
        row.llm_base_url = base_url.strip() or None
    if model is not None:
        row.llm_model = model.strip() or None
    if api_key is not None:
        row.llm_api_key = api_key.strip() or None
        row.llm_verified_at = None
        row.llm_verify_error = None
    if debug_mode is not None:
        row.debug_mode = debug_mode
    if search_provider is not None:
        row.search_provider = search_provider
    if search_api_key is not None:
        # 传空串表示清空；检索 key 与模型 key 各自独立，互不影响
        row.search_api_key = search_api_key.strip() or None

    await session.commit()
    await session.refresh(row)
    return await public_view(session)


async def test_connection(
    session: AsyncSession,
    *,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """测一次连接：请求 ``{base_url}/models``，记录耗时与结果。

    参数留空时用已保存的配置（此时可以用库里的明文 key）。

    :return: ``{ok, latency_ms, models, error}``。
    :raises AppError: 地址都没填时 400。
    """
    row = await get_row(session)
    url_base = (base_url if base_url is not None else row.llm_base_url) or ""
    key = api_key if api_key is not None else (row.llm_api_key or "")
    model_name = (model if model is not None else row.llm_model) or ""

    if not url_base.strip():
        raise AppError(ErrorCode.BAD_REQUEST, "请先填写 Base URL", status_code=400)

    url = f"{url_base.rstrip('/')}/models"
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(url, headers=headers)
        latency_ms = int((time.perf_counter() - started) * 1000)
        if response.status_code >= 400:
            error = f"HTTP {response.status_code}：{response.text[:200]}"
            row.llm_verify_error = error
            row.llm_verified_at = None
            await session.commit()
            return {"ok": False, "latency_ms": latency_ms, "models": [], "error": error}

        payload = response.json()
        names = [str(item.get("id")) for item in payload.get("data", []) if item.get("id")]
        error = None
        if model_name and names and model_name not in names:
            # 不算失败：网关可能不列全部模型，但要提示一下
            error = f"接口可连通，但模型列表里没有 {model_name}"
        row.llm_verify_error = error
        row.llm_verified_at = None if error else datetime.now()
        await session.commit()
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "models": names[:50],
            "error": error,
        }
    except Exception as exc:  # noqa: BLE001 - 网络错误原样回给用户更有用
        latency_ms = int((time.perf_counter() - started) * 1000)
        error = f"{type(exc).__name__}: {exc}"
        row.llm_verify_error = error[:500]
        row.llm_verified_at = None
        await session.commit()
        return {"ok": False, "latency_ms": latency_ms, "models": [], "error": error}


async def resolve_llm(session: AsyncSession) -> tuple[str, str, str] | None:
    """执行层用：返回 ``(base_url, api_key, model)``，不可用时返回 ``None``。

    调试模式下一律返回 ``None``——那表示「按规则跑，不调模型」，不是错误。
    """
    row = await get_row(session)
    if row.debug_mode or not is_llm_ready(row):
        return None
    return (row.llm_base_url or "", row.llm_api_key or "", row.llm_model or "")
