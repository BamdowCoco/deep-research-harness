"""异步引擎与会话。

职责
    创建 ``AsyncEngine`` 与 ``SessionLocal``，供 API 与服务层共用。

为什么
    导入模块时不连库，真正连接发生在第一次查询——健康检查与单测因此不依赖
    MySQL 是否已启动。

边界
    一次请求一个 session、一次 ``commit``；不要在模块级共享 session。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings

engine = create_async_engine(
    get_settings().database_url, pool_pre_ping=True, pool_size=5, max_overflow=5
)
SessionLocal = async_sessionmaker(bind=engine, expire_on_commit=False, class_=AsyncSession)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
