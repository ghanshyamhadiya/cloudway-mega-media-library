import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.config import get_settings
from app.services import throughput


async def test_health_has_request_id(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"]


async def test_ready_reports_each_dependency(
    client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "media_cache_enabled", True)
    monkeypatch.setattr(get_settings(), "media_cache_dir", tmp_path / "cache")
    monkeypatch.setattr(get_settings(), "mega_service_url", None)

    response = await client.get("/api/v1/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": True, "media_cache": True},
    }


async def test_ready_fails_when_the_bridge_is_unreachable(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Port 9 (discard) on loopback is not listening in test environments.
    monkeypatch.setattr(get_settings(), "mega_service_url", "http://127.0.0.1:9")

    response = await client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json()["checks"]["mega_bridge"] is False


async def test_metrics_are_disabled_without_a_token(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/metrics")).status_code == 404


async def test_metrics_require_the_token_and_expose_counters(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "metrics_token", SecretStr("t" * 40))
    account = uuid.uuid4()
    throughput.record(account, 4 * 1024 * 1024, 2.0)

    refused = await client.get("/api/v1/metrics", headers={"Authorization": "Bearer wrong"})
    allowed = await client.get("/api/v1/metrics", headers={"Authorization": "Bearer " + "t" * 40})

    assert refused.status_code == 401
    assert allowed.status_code == 200
    assert "cloudway_stream_cache_fallbacks_total" in allowed.text
    assert f'account="{account}"' in allowed.text
