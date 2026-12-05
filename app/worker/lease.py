"""租约：认领排队运行，崩溃后回收。

职责
    用 ``SELECT ... FOR UPDATE SKIP LOCKED`` 认领一条 ``queued`` 运行，写入
    ``worker_id`` 与 ``locked_until``；进程崩溃后由回收逻辑把过期租约放回队列。

为什么用租约而不是简单轮询
    多个 worker 同时抢同一条任务会重复执行；行锁 + 租约让「谁在跑、跑到什么时候」
    成为可查询的状态，崩溃后不需要人工介入。

边界
    租约只保证「不会被两个 worker 同时跑」；它依赖「单次运行时长 < 租约时长」——
    一次运行是秒级，60 秒租约足够。若将来接入慢检索或长任务，必须补心跳续租，
    否则运行到一半就会被回收、再来一个 worker 重跑同一批节点。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Run, RunStatus


async def recover_stale(
    session: AsyncSession, *, now: datetime | None = None, orphan_grace_seconds: int = 120
) -> int:
    """把租约过期、或压根没有租约的 ``running`` 运行放回队列。

    两类都要收：
    - **租约过期**：worker 崩在半路，``locked_until`` 到点没人续；
    - **没有租约**（``locked_until IS NULL``）：外部脚本把运行置成 running 却没写租约，
      或进程在「置状态」与「写租约」之间被杀。只认过期条件的话这类运行会永远停在
      ``running``，界面上看就是「卡住」。给它一个宽限期，避免和刚认领还没写租约的
      worker 抢。

    :param session: 数据库会话。
    :param now: 参考时间，默认当前本地时间。
    :param orphan_grace_seconds: 无租约运行至少停了多久才回收。
    :return: 回收条数。
    """
    current = now or datetime.now()
    orphan_before = current - timedelta(seconds=orphan_grace_seconds)
    stmt = (
        update(Run)
        .where(
            Run.status == RunStatus.RUNNING,
            or_(
                and_(Run.locked_until.is_not(None), Run.locked_until < current),
                and_(
                    Run.locked_until.is_(None),
                    func.coalesce(Run.started_at, Run.created_at) < orphan_before,
                ),
            ),
        )
        .values(status=RunStatus.QUEUED, worker_id=None, locked_until=None)
    )
    result = await session.execute(stmt)
    await session.commit()
    return int(result.rowcount or 0)


async def renew(
    session: AsyncSession, *, run_id: str, worker_id: str, lease_seconds: int = 60
) -> bool:
    """续租：把 ``locked_until`` 再往后推一段。

    只更新「仍是当前 worker 在跑」的行：条件里带 ``worker_id`` 与 ``running``，
    这样任务已被回收或已结束时续租会自然失败，心跳据此停止——避免两个 worker 都以为自己在跑。

    :param session: 数据库会话。
    :param run_id: 运行主键。
    :param worker_id: 当前 worker 标识。
    :param lease_seconds: 本次续租的时长。
    :return: 是否续租成功（False 表示这条已经不归我们了）。
    """
    stmt = (
        update(Run)
        .where(
            Run.id == run_id,
            Run.worker_id == worker_id,
            Run.status == RunStatus.RUNNING,
        )
        .values(locked_until=datetime.now() + timedelta(seconds=lease_seconds))
    )
    result = await session.execute(stmt)
    await session.commit()
    return bool(result.rowcount)


async def claim(session: AsyncSession, worker_id: str, *, lease_seconds: int = 60) -> Run | None:
    """认领一条排队运行。

    :param session: 数据库会话。
    :param worker_id: 当前 worker 标识。
    :param lease_seconds: 租约时长。
    :return: 认领到的运行；没有可认领任务时返回 ``None``。
    """
    stmt = (
        select(Run)
        .where(Run.status == RunStatus.QUEUED)
        .order_by(Run.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    run = (await session.execute(stmt)).scalar_one_or_none()
    if run is None:
        return None

    run.status = RunStatus.RUNNING
    run.worker_id = worker_id
    run.locked_until = datetime.now() + timedelta(seconds=lease_seconds)
    await session.commit()
    await session.refresh(run)
    return run
