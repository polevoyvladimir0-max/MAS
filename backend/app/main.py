import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.endpoints.ws import websocket_capture_endpoint
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.storage import get_minio_storage

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Startup / shutdown lifecycle."""
    # Startup: ensure MinIO bucket exists
    try:
        storage = get_minio_storage()
        await storage.ensure_bucket()
        logger.info("MinIO bucket check complete")
    except Exception:
        logger.warning("MinIO not available — audio upload will fail until connected")
    yield
    # Shutdown: nothing to clean up for now
    logger.info("Application shutting down")


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled exception on %s %s", request.method, request.url)
    return JSONResponse(
        status_code=500,
        content={"detail": str(exc)},
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

# WebSocket route (mounted directly, not through api_router)
app.websocket("/api/v1/ws/capture/{qr_token}")(websocket_capture_endpoint)


@app.get("/")
async def root():
    return {"message": f"{settings.APP_NAME} v{settings.APP_VERSION}"}
