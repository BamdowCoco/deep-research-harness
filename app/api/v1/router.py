from fastapi import APIRouter

from app.api.v1.endpoints import events, health, runs

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(runs.router)
api_router.include_router(events.router)
