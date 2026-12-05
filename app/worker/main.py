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

执行期间有心跳续租（``_heartbeat``），所以慢任务不会因为租约到期被误回收。
"""

from __future__ import annotations

import asyncio
import os
import socket
import time
from contextlib import suppress

from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.db.session import SessionLocal
from app.services.runs import execute_run
from app.worker.lease import claim, recover_stale, renew

WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
RECOVER_INTERVAL_SECONDS = 30
logger = get_logger(__name__)


async def _heartbeat(run_id: str, worker_id: str, lease_seconds: int) -> None:
    """执行期间周期性续租，直到任务不再归我们或进程退出。

    周期取租约的 1/3：既能在租约过期前续上，又不会把数据库刷得太频繁。
    续租失败（被回收 / 已结束 / worker 换人）立刻停止，避免和别的 worker 抢同一条。
    """
    interval = max(1.0, lease_seconds / 3)
    while True:
        await asyncio.sleep(interval)
        async with SessionLocal() as session:
            ok = await renew(
                session, run_id=run_id, worker_id=worker_id, lease_seconds=lease_seconds
            )
        if not ok:
            logger.info("worker.heartbeat_stopped", extra={"run_id": run_id})
            return
        logger.debug("worker.heartbeat", extra={"run_id": run_id})


async def run_once() -> bool:
    """认领并执行一条任务。

    :return: 是否真的执行了一条；``False`` 表示队列为空。
    """
    lease_seconds = get_settings().worker_lease_seconds
    async with SessionLocal() as session:
        run = await claim(session, WORKER_ID, lease_seconds=lease_seconds)
        if run is None:
            return False
        logger.info("worker.claim", extra={"run_id": run.id, "lease_seconds": lease_seconds})
        heartbeat = asyncio.create_task(_heartbeat(run.id, WORKER_ID, lease_seconds))
        try:
            await execute_run(session, run)
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        return True


async def _safe_recover() -> int:
    """回收过期租约，但不让数据库异常拖死 worker。

    真实事故：回收的 UPDATE 撞上 ``Lock wait timeout exceeded``（另一个事务长时间
    占着行锁），异常没被捕获，worker 进程直接退出，之后新建的任务一直排队、
    界面上就是「为什么一直在排队」。

    :return: 回收条数；失败返回 0。
    """
    try:
        async with SessionLocal() as session:
            return await recover_stale(session)
    except Exception as exc:  # noqa: BLE001 - 回收失败不该终止进程
        logger.warning("worker.recover_failed", extra={"error": str(exc)})
        return 0


async def main(interval_seconds: float = 1.0) -> None:
    """worker 主循环：先回收过期租约，再持续消费，空闲时定期回收。"""
    setup_logging()
    recovered = await _safe_recover()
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
            recovered = await _safe_recover()
            if recovered:
                logger.info("worker.recovered", extra={"count": recovered})
            last_recover = time.monotonic()


if __name__ == "__main__":
    asyncio.run(main())
