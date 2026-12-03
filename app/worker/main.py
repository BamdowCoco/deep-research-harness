"""worker 进程：恢复过期租约，循环认领并执行。

单独运行：

.. code-block:: text

    uv run python -m app.worker.main

为什么先轮询而不是消息队列
    W1 的任务量很小，MySQL 的 ``SKIP LOCKED`` 已足够；引入 Redis 只会多一个要
    运维的组件。等并发上来再换队列，接口不变。
"""

from __future__ import annotations

import asyncio
import os
import socket

from app.core.logging import get_logger, setup_logging
from app.db.session import SessionLocal
from app.services.runs import execute_run
from app.worker.lease import claim, recover_stale

WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
logger = get_logger(__name__)


async def run_once() -> bool:
    """认领并执行一条任务。

    :return: 是否真的执行了一条；``False`` 表示队列为空。
    """
    async with SessionLocal() as session:
        run = await claim(session, WORKER_ID)
        if run is None:
            return False
        logger.info("worker.claim", extra={"run_id": run.id})
        await execute_run(session, run)
        return True


async def main(interval_seconds: float = 1.0) -> None:
    """worker 主循环：先回收过期租约，再持续消费。"""
    setup_logging()
    async with SessionLocal() as session:
        recovered = await recover_stale(session)
    logger.info("worker.start", extra={"worker_id": WORKER_ID, "recovered": recovered})

    while True:
        worked = await run_once()
        if not worked:
            await asyncio.sleep(interval_seconds)


if __name__ == "__main__":
    asyncio.run(main())
