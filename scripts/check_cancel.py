"""临时验证脚本：运行中被另一个「进程」取消，工人在下一个节点边界停下。

不进测试集，只用于本次端到端演示（需要本机 MySQL 已启动）。
"""

import asyncio

from sqlalchemy import select

from app.db.models import Run, RunStatus
from app.db.session import SessionLocal
from app.services.runs import create_run, execute_run


async def main() -> None:
    async with SessionLocal() as session:
        run = await create_run(session, topic="取消验证：运行中被叫停")
        run_id = run.id

    # 另一个会话（模拟 API 进程）置位取消标记
    async with SessionLocal() as other:
        row = await other.get(Run, run_id)
        assert row is not None
        row.cancel_requested = True
        await other.commit()

    async with SessionLocal() as worker_session:
        run = (await worker_session.execute(select(Run).where(Run.id == run_id))).scalar_one()
        result = await execute_run(worker_session, run)

    async with SessionLocal() as session:
        final = await session.get(Run, run_id)
        assert final is not None
        print("status:", final.status, "| steps:", final.used_steps, "| result:", result["status"])
        assert final.status == RunStatus.CANCELLED, final.status


asyncio.run(main())