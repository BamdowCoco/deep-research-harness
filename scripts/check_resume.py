"""临时验证脚本：进程在跑到一半时被杀，租约回收后从断点续跑。

模拟方式：把 ``_stage_evidence`` 换成抛 ``SystemExit`` 的函数——``SystemExit`` 不是
``Exception``，不会被 ``execute_run`` 的兜底捕获，等价于进程被直接杀掉：
运行停在 ``running``，已完成的 planner / search 步骤留在库里。

之后按 worker 的真实流程走：等租约过期 → ``recover_stale`` 放回队列 → ``claim`` →
``execute_run`` 续跑。断言续跑只补了后三个节点。

不进测试集，只用于本次端到端演示（需要本机 MySQL 已启动）。
"""

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import select

from app.db.models import Run, RunStatus, RunStep
from app.db.session import SessionLocal
from app.services import runs as run_service
from app.worker.lease import claim, recover_stale


async def main() -> None:
    async with SessionLocal() as session:
        run = await run_service.create_run(session, topic="续跑验证：进程被杀后接着跑")
        run_id = run.id
    print("run:", run_id)

    # ── 第一次执行：跑到 evidence 前被杀 ──────────────────────────────
    original = run_service._stage_evidence

    async def crash(*_args, **_kwargs):
        raise SystemExit("模拟进程被杀")

    run_service._stage_evidence = crash  # type: ignore[assignment]
    try:
        async with SessionLocal() as session:
            run = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one()
            try:
                await run_service.execute_run(session, run)
            except SystemExit:
                print("已被杀：异常穿出 execute_run，与 kill 一致")
    finally:
        run_service._stage_evidence = original  # type: ignore[assignment]

    async with SessionLocal() as session:
        run = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one()
        stmt = select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq)
        steps = (await session.execute(stmt)).scalars().all()
        print("崩溃后状态:", run.status, "| 步骤:", [(s.seq, s.node) for s in steps])
        assert run.status == RunStatus.RUNNING, run.status
        assert [s.node for s in steps] == ["planner", "search"], [s.node for s in steps]

        # 租约到期（worker 不再心跳）
        run.locked_until = datetime.now() - timedelta(seconds=1)
        await session.commit()

    # ── 租约回收 → 重新认领 → 续跑 ────────────────────────────────────
    async with SessionLocal() as session:
        recovered = await recover_stale(session)
        print("回收条数:", recovered)

    async with SessionLocal() as session:
        run = await claim(session, "worker-after-restart")
        assert run is not None and run.id == run_id
        result = await run_service.execute_run(session, run)

    async with SessionLocal() as session:
        run = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one()
        stmt = select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.seq)
        steps = (await session.execute(stmt)).scalars().all()
        nodes = [s.node for s in steps]
        print("续跑后状态:", run.status, "| 步骤:", [(s.seq, s.node) for s in steps])
        print("结果:", result)
        assert run.status == RunStatus.COMPLETED, run.status
        # 关键断言：planner / search 没有被重跑，seq 连续不重复
        assert nodes == ["planner", "search", "evidence_judge", "writer", "verifier"], nodes
        assert [s.seq for s in steps] == [1, 2, 3, 4, 5], [s.seq for s in steps]


asyncio.run(main())