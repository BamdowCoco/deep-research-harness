"""代码执行审批接口。

职责
    列出待确认的代码、批准或拒绝；批准后由图恢复并执行。

边界
    仅返回待处理项；已处理再次点击返回 409。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.services import approvals as approval_service

router = APIRouter(prefix="/approvals", tags=["approvals"])


class DecisionIn(BaseModel):
    approver_id: str = Field(min_length=1, max_length=64)


@router.get("")
async def list_approvals(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    return await approval_service.list_pending(session)


@router.post("/{approval_id}/approve")
async def approve(
    approval_id: int, payload: DecisionIn, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    return await approval_service.decide(
        session, approval_id=approval_id, approved=True, approver_id=payload.approver_id
    )


@router.post("/{approval_id}/reject")
async def reject(
    approval_id: int, payload: DecisionIn, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    return await approval_service.decide(
        session, approval_id=approval_id, approved=False, approver_id=payload.approver_id
    )
