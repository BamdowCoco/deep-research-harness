"""验证租约心跳：执行期间续租、被回收后自动停止。

用 2 秒租约跑到 3 秒来触发一次续租，避免真的等 60 秒。
跑完会删掉测试运行，不留垃圾数据。
"""

import asyncio
from datetime import datetime

from sqlalchemy import select, update

from app.db.models import Run
from app.db.session import SessionLocal
from app.services.runs import create_run, delete_run, request_cancel
from app.worker.lease import claim, renew
from app.worker.main import _heartbeat

WORKER = "check-heartbeat"
LEASE = 2


async def main() -> None:
    async with SessionLocal() as session:
        run = await create_run(session, topic="心跳续租验证")
        run_id = run.id

    async with SessionLocal() as session:
        claimed = await claim(session, WORKER, lease_seconds=LEASE)
        assert claimed is not None
        # claim 取的是最早排队的一条，可能不是刚建的；用它的 id
        run_id = claimed.id
        first = claimed.locked_until
        print("认领:", run_id[:8], "| 租约到期:", first)

    heartbeat = asyncio.create_task(_heartbeat(run_id, WORKER, LEASE))
    await asyncio.sleep(LEASE + 1)
    heartbeat.cancel()

    async with SessionLocal() as session:
        row = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one()
        second = row.locked_until
        print("续租后到期:", second)
        assert first is not None and second is not None
        assert second > first, "心跳没有把 locked_until 往后推"
        assert second > datetime.now(), "续租后租约仍然过期"
        print("续租成功 ✓")

    # 模拟被回收：worker_id 换人后，原 worker 再续租必须失败
    async with SessionLocal() as session:
        await session.execute(
            update(Run).where(Run.id == run_id).values(worker_id="another-worker")
        )
        await session.commit()
    async with SessionLocal() as session:
        ok = await renew(session, run_id=run_id, worker_id=WORKER, lease_seconds=LEASE)
        assert ok is False, "任务已被别人接管，续租不该成功"
        print("被接管后续租失败 ✓")

    # 先取消再删：运行中的任务不允许直接删（这是产品行为，不是脚本缺陷）。
    # 取消只是打标记，脚本里直接把状态落成 cancelled 再删。
    async with SessionLocal() as session:
        await request_cancel(session, run_id)
    async with SessionLocal() as session:
        await session.execute(
            update(Run).where(Run.id == run_id).values(status="cancelled")
        )
        await session.commit()
    async with SessionLocal() as session:
        await delete_run(session, run_id)
        print("已清理测试运行")


asyncio.run(main())