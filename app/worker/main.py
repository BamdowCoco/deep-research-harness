"""worker 进程：回收过期租约，循环认领并执行。

单独运行：

.. code-block:: text

    uv run python -m app.worker.main

为什么先轮询而不是消息队列
    W1 的任务量很小，MySQL 的 ``SKIP LOCKED`` 已足够；引入 Redis 只会多一个要
    运维的组件。等并发上来再换队列，接口不变。

为什么循环里也要回收租约
    只在启动时回收，意味着「A 进程崩了，要等 B 进程重启」才被捡回来。
    空闲时每 30 秒扫一次过期租约，崩溃的任务最多等一轮就被另一个 worker 接着跑。
"""

from __future__ import annotations

import asyncio
import os
import socket
import time

from app.core.logging import get_logger, setup_logging
from app.db.session import SessionLocal
from app.services.runs import execute_run
from app.worker.lease import claim, recover_stale

WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
RECOVER_INTERVAL_SECONDS = 30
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
    """worker 主循环：先回收过期租约，再持续消费，空闲时定期回收。"""
    setup_logging()
    async with SessionLocal() as session:
        recovered = await recover_stale(session)
    logger.info("worker.start", extra={"worker_id": WORKER_ID, "recovered": recovered})

    last_recover = time.monotonic()
    while True:
        try:
            worked = await run_once()
        except Exception as exc:  # noqa: BLE001 - 单条任务失败不能拖死整个 worker
            # 运行失败已经在 execute_run 里落成 failed 终态，这里只保证进程继续消费下一条
            logger.error("worker.run_failed", extra={"error": str(exc)})
            worked = False
        if not worked:
            await asyncio.sleep(interval_seconds)

        if time.monotonic() - last_recover >= RECOVER_INTERVAL_SECONDS:
            async with SessionLocal() as session:
                recovered = await recover_stale(session)
            if recovered:
                logger.info("worker.recovered", extra={"count": recovered})
            last_recover = time.monotonic()


if __name__ == "__main__":
    asyncio.run(main())
