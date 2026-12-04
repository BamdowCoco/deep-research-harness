from fastapi import APIRouter

from app.api.v1.endpoints import approvals, evals, events, health, runs, sandbox, settings

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(runs.router)
api_router.include_router(events.router)
api_router.include_router(sandbox.router)
api_router.include_router(approvals.router)
api_router.include_router(evals.router)
api_router.include_router(settings.router)