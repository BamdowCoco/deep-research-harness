"""FastAPI 入口：request_id、统一异常与路由。

职责
    组装应用：中间件、异常处理、``/api/v1`` 路由。

为什么
    启动阶段不连库，健康检查与单测因此不依赖 MySQL；业务错误统一翻译成带
    ``request_id`` 的 JSON，调用方拿稳定的 ``code``，而不是会随实现变化的堆栈。

边界
    - 只做 HTTP 层翻译，不写业务判断；
    - ``request_id`` 缺失时生成，响应头回传，用于串联日志与 ``run_steps``。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import get_logger, setup_logging

settings = get_settings()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    logger.info("app.start", extra={"app": settings.app_name, "env": settings.env})
    yield
    logger.info("app.stop")


app = FastAPI(title="深度研究流水线", version="0.1.0", lifespan=lifespan)

# 工作台 dev server（5173）与本地调试需要跨域
if settings.is_dev:
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
    )


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "code": exc.code,
            "message": exc.message,
            "detail": exc.detail,
            "request_id": getattr(request.state, "request_id", "-"),
        },
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled", extra={"path": request.url.path})
    return JSONResponse(
        status_code=500,
        content={
            "code": ErrorCode.INTERNAL,
            "message": "服务内部错误",
            "request_id": getattr(request.state, "request_id", "-"),
        },
    )


app.include_router(api_router, prefix=settings.api_prefix)
