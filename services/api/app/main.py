import asyncio
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import cast

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import delete

from app.api.v1.library_sync import worker as library_sync_worker
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.db.session import AsyncSessionFactory, engine
from app.models.file_index import FileThumbnail
from app.providers.base import ProviderError
from app.providers.mega_service import close_service_providers
from app.services import cache_cleanup, media_filler
from app.services.media_cache import CacheError, get_media_cache

configure_logging()
logger = logging.getLogger("app.error")
settings = get_settings()
DEVELOPMENT_CORS_ORIGIN_REGEX = r"^https?://(?:localhost|127\.0\.0\.1)(?::\d+)?$"
PROVIDER_ERROR_STATUS = {
    "REAUTH_REQUIRED": 401,
    "AUTH_FAILED": 401,
    "NOT_FOUND": 404,
    "UNSUPPORTED_MEDIA": 415,
    "RATE_LIMITED": 429,
    "PROVIDER_UNAVAILABLE": 503,
    "TRANSCODE_UNAVAILABLE": 503,
    "PROVIDER_TIMEOUT": 504,
}


def origin_is_allowed(origin: str | None) -> bool:
    if origin is None:
        return False
    return origin in settings.cors_origins or (
        settings.app_env == "development"
        and re.fullmatch(DEVELOPMENT_CORS_ORIGIN_REGEX, origin) is not None
    )


CACHE_SWEEP_INTERVAL_SECONDS = 60.0


async def reconcile_cache() -> None:
    try:
        async with AsyncSessionFactory() as db:
            await cache_cleanup.prune_orphans(db)
    except Exception:
        # A database outage is not evidence that local media was deleted.
        logger.exception("cache_reconciliation_failed")


async def sweep_media_cache() -> None:
    while True:
        await asyncio.sleep(CACHE_SWEEP_INTERVAL_SECONDS)
        try:
            await get_media_cache().sweep_idle()
            await media_filler.reap_closed_fillers()
            await reconcile_cache()
        except Exception:
            logger.exception("media_cache_sweep_failed")


async def sweep_thumbnails() -> None:
    while True:
        try:
            cutoff = datetime.now(UTC) - timedelta(days=settings.thumbnail_retention_days)
            async with AsyncSessionFactory() as db:
                await db.execute(delete(FileThumbnail).where(FileThumbnail.fetched_at < cutoff))
                await db.commit()
        except Exception:
            logger.exception("thumbnail_cache_sweep_failed")
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    sweeper: asyncio.Task[None] | None = None
    if settings.media_cache_enabled:
        # Fails startup if another API process already serves this cache.
        get_media_cache().claim_ownership()
        # Unpinned entries are session data: a restart ends every session.
        await get_media_cache().purge_on_startup()
        await reconcile_cache()
        sweeper = asyncio.create_task(sweep_media_cache(), name="media-cache-sweeper")
    sync_worker = asyncio.create_task(library_sync_worker(), name="library-sync")
    thumbnail_sweeper = asyncio.create_task(sweep_thumbnails(), name="thumbnail-sweeper")
    try:
        yield
    finally:
        sync_worker.cancel()
        thumbnail_sweeper.cancel()
        await asyncio.gather(sync_worker, thumbnail_sweeper, return_exceptions=True)
        if sweeper is not None:
            sweeper.cancel()
            await asyncio.gather(sweeper, return_exceptions=True)
        await media_filler.stop_all_fillers()
        await close_service_providers()
        await engine.dispose()
        if settings.media_cache_enabled:
            get_media_cache().release_ownership()


app = FastAPI(
    title="Multi Cloud API",
    version="0.1.0",
    docs_url=None if settings.app_env == "production" else "/docs",
    redoc_url=None if settings.app_env == "production" else "/redoc",
    openapi_url=None if settings.app_env == "production" else "/openapi.json",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=(
        DEVELOPMENT_CORS_ORIGIN_REGEX if settings.app_env == "development" else None
    ),
    allow_credentials=True,
    allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"],
)
app.add_middleware(RequestContextMiddleware, hsts=settings.app_env == "production")
app.include_router(api_router, prefix="/api/v1")


def error_body(
    request: Request, code: str, message: str, details: object = None
) -> dict[str, object]:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": getattr(request.state, "request_id", "unknown"),
            "details": details or {},
        }
    }


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    code = {401: "AUTH_REQUIRED", 409: "CONFLICT", 429: "RATE_LIMITED"}.get(
        exc.status_code, "REQUEST_REJECTED"
    )
    # Keep the exception's own headers (Retry-After on a 429, for instance).
    return JSONResponse(
        error_body(request, code, str(exc.detail)),
        status_code=exc.status_code,
        headers=exc.headers,
    )


@app.exception_handler(CacheError)
async def cache_error(request: Request, exc: CacheError) -> JSONResponse:
    return JSONResponse(
        error_body(request, "CACHE_UNAVAILABLE", "Media cache is busy. Please retry."),
        status_code=503,
    )


@app.exception_handler(ProviderError)
async def provider_error(request: Request, exc: Exception) -> JSONResponse:
    """Preserve the provider failure reason so clients can react specifically.

    Playback needs to tell "reconnect this account" apart from "the provider is
    throttling us" and from a plain network drop; a single opaque status cannot
    express that.
    """
    failure = cast(ProviderError, exc)
    return JSONResponse(
        error_body(request, failure.code, failure.safe_message),
        status_code=PROVIDER_ERROR_STATUS.get(failure.code, 502),
    )


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    details = [
        {"location": list(error["loc"]), "message": error["msg"], "type": error["type"]}
        for error in exc.errors()
    ]
    return JSONResponse(
        error_body(request, "INVALID_REQUEST", "Request validation failed", details),
        status_code=422,
    )


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception(
        "unhandled_request_error",
        extra={
            "request_id": getattr(request.state, "request_id", "unknown"),
            "method": request.method,
            "path": request.url.path,
        },
        exc_info=exc,
    )
    headers: dict[str, str] = {}
    origin = request.headers.get("Origin")
    if origin_is_allowed(origin):
        assert origin is not None
        headers = {
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Origin": origin,
            "Vary": "Origin",
        }
    return JSONResponse(
        error_body(request, "INTERNAL_ERROR", "The request could not be completed"),
        status_code=500,
        headers=headers,
    )
