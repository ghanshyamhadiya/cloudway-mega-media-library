import secrets
import uuid
from typing import Annotated

import anyio
import httpx
from fastapi import APIRouter, Header, HTTPException, Response, status
from sqlalchemy import text

from app.api.deps import Config, Db
from app.api.v1 import files as files_api
from app.db.session import engine
from app.services import media_filler, throughput
from app.services.media_cache import get_media_cache

router = APIRouter(tags=["health"])

BRIDGE_TIMEOUT_SECONDS = 3.0


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up and serving. Checks nothing else."""
    return {"status": "ok"}


async def check_cache_writable(directory: str) -> bool:
    probe = anyio.Path(directory) / f".ready-{uuid.uuid4().hex}"
    try:
        await probe.parent.mkdir(parents=True, exist_ok=True)
        await probe.write_bytes(b"ok")
        await probe.unlink()
    except OSError:
        return False
    return True


async def check_bridge(base_url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=BRIDGE_TIMEOUT_SECONDS, trust_env=False) as client:
            response = await client.get(f"{base_url.rstrip('/')}/health")
    except httpx.HTTPError:
        return False
    return response.status_code == 200


@router.get("/ready")
async def readiness(response: Response, db: Db, settings: Config) -> dict[str, object]:
    """Readiness: every dependency playback needs is reachable.

    Reports each check by name so an operator sees which one failed. The MEGA
    bridge and the media cache are only checked when they are configured.
    """
    checks: dict[str, bool] = {}
    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = True
    except Exception:
        checks["database"] = False
    if settings.mega_service_url:
        checks["mega_bridge"] = await check_bridge(settings.mega_service_url)
    if settings.media_cache_enabled:
        checks["media_cache"] = await check_cache_writable(str(settings.media_cache_dir))
    ready = all(checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "not_ready", "checks": checks}


def _metric(lines: list[str], name: str, kind: str, help_text: str, value: float) -> None:
    lines += [f"# HELP {name} {help_text}", f"# TYPE {name} {kind}", f"{name} {value:g}"]


@router.get("/metrics", include_in_schema=False)
async def metrics(
    settings: Config, authorization: Annotated[str | None, Header()] = None
) -> Response:
    """Prometheus metrics, disabled unless ``METRICS_TOKEN`` is set.

    Scrapers send ``Authorization: Bearer <token>``. Labels carry account UUIDs
    only, never emails or file names.
    """
    token = settings.metrics_token
    if token is None:
        raise HTTPException(404, "Not found")
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not secrets.compare_digest(supplied.encode(), token.get_secret_value().encode()):
        raise HTTPException(401, "Metrics require a valid token")

    lines: list[str] = []
    if settings.media_cache_enabled:
        cache = get_media_cache()
        entries = cache.entries()
        _metric(
            lines, "cloudway_cache_bytes", "gauge", "Media cache disk usage", cache.total_bytes()
        )
        _metric(lines, "cloudway_cache_max_bytes", "gauge", "Media cache cap", cache.max_bytes)
        _metric(lines, "cloudway_cache_entries", "gauge", "Cached titles", len(entries))
        _metric(
            lines,
            "cloudway_cache_pinned_entries",
            "gauge",
            "Titles kept offline",
            sum(1 for entry in entries if entry.pinned),
        )
    _metric(
        lines,
        "cloudway_fillers_active",
        "gauge",
        "Background cache fillers running",
        media_filler.active_count(),
    )
    counters = files_api.CACHE_METRICS
    _metric(
        lines,
        "cloudway_stream_cache_hits_total",
        "counter",
        "Ranges served from disk",
        counters["hits"],
    )
    _metric(
        lines,
        "cloudway_stream_cache_fallbacks_total",
        "counter",
        "Ranges proxied directly because the cache could not answer",
        counters["fallbacks"],
    )
    _metric(
        lines,
        "cloudway_download_cache_hits_total",
        "counter",
        "Downloads served from disk",
        counters["download_hits"],
    )
    _metric(
        lines,
        "cloudway_transcodes_active",
        "gauge",
        "Live conversions in progress",
        len(files_api._transcode_heartbeats),
    )
    _metric(
        lines,
        "cloudway_syncs_running",
        "gauge",
        "Library syncs in progress",
        len(files_api._syncs_running),
    )
    checked_out = getattr(engine.pool, "checkedout", None)
    if callable(checked_out):
        _metric(
            lines,
            "cloudway_db_connections_in_use",
            "gauge",
            "Pooled DB connections in use",
            checked_out(),
        )
    lines += [
        "# HELP cloudway_provider_throughput_bytes_per_second Measured provider delivery rate",
        "# TYPE cloudway_provider_throughput_bytes_per_second gauge",
    ]
    for account_id, sample in throughput.snapshot().items():
        lines.append(
            f'cloudway_provider_throughput_bytes_per_second{{account="{account_id}"}} '
            f"{sample.bytes_per_second:g}"
        )
    return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")
