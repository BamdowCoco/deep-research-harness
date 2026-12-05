"""设置接口：模型 API、检索源与调试模式。

职责
    读配置（密钥掩码）、保存配置、测一次连接。

边界
    - 读接口永不返回完整 key，只给尾部四位；
    - 测试接口允许传候选参数，先在页面上验通再保存，避免「存了才发现连不上」；
    - 调试模式是显式开关，不是缺省回退：打开它就意味着「这次不用模型，按规则跑」。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.services import settings as settings_service

router = APIRouter(prefix="/settings", tags=["settings"])


class SettingsIn(BaseModel):
    provider: str | None = Field(default=None, max_length=32)
    base_url: str | None = Field(default=None, max_length=255)
    model: str | None = Field(default=None, max_length=128)
    api_key: str | None = Field(default=None, max_length=512)
    debug_mode: bool | None = None
    search_provider: str | None = Field(
        default=None, pattern="^(mock|searxng|bing|tavily|deepseek)$"
    )
    #: 检索服务自己的 key（Tavily 等）。留空时 DeepSeek 搜索回退用它上面的模型 key。
    search_api_key: str | None = Field(default=None, max_length=512)


class TestIn(BaseModel):
    base_url: str | None = Field(default=None, max_length=255)
    model: str | None = Field(default=None, max_length=128)
    api_key: str | None = Field(default=None, max_length=512)


@router.get("")
async def read_settings(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """当前配置 + 厂商预设 + 能否执行。"""
    return await settings_service.public_view(session)


@router.put("")
async def write_settings(
    payload: SettingsIn, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """保存配置；``api_key`` 传空串表示清空，不传表示保持原值。"""
    return await settings_service.update(
        session,
        provider=payload.provider,
        base_url=payload.base_url,
        model=payload.model,
        api_key=payload.api_key,
        debug_mode=payload.debug_mode,
        search_provider=payload.search_provider,
        search_api_key=payload.search_api_key,
    )


@router.post("/test")
async def test_settings(
    payload: TestIn, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """测一次连通性：不传参数就用已保存的配置。"""
    return await settings_service.test_connection(
        session, base_url=payload.base_url, model=payload.model, api_key=payload.api_key
    )
