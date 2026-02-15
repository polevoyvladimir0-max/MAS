"""API v1 router — aggregates all endpoint modules."""

from fastapi import APIRouter

from app.api.v1.endpoints.encounters import router as encounters_router
from app.api.v1.endpoints.notes import router as notes_router
from app.api.v1.endpoints.pipeline import router as pipeline_router
from app.api.v1.endpoints.recording import router as recording_router

api_router = APIRouter(prefix="/api/v1")

# Health check
@api_router.get("/health")
async def health_check():
    return {"status": "ok", "service": "dental-agent-backend"}


# Mount endpoint routers
api_router.include_router(encounters_router)
api_router.include_router(notes_router)
api_router.include_router(pipeline_router)
api_router.include_router(recording_router)
