import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.main import origin_is_allowed, settings
from app.models.session import Session
from app.services.auth import hash_password, verify_password
from tests.conftest import SessionFactory

USER = {
    "email": "person@example.com",
    "password": "correct horse battery staple",
    "display_name": "Person",
}


async def test_register_me_logout_lifecycle(client: AsyncClient) -> None:
    registered = await client.post("/api/v1/auth/register", json=USER)
    assert registered.status_code == 201
    assert registered.json()["email"] == USER["email"]
    assert "multi_session" in registered.cookies
    assert "multi_csrf" in registered.cookies

    raw_token = registered.cookies["multi_session"]
    async with SessionFactory() as db:
        stored = (await db.execute(select(Session))).scalar_one()
        assert stored.token_hash == hashlib.sha256(raw_token.encode()).hexdigest()
        assert raw_token != stored.token_hash

    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200

    rejected = await client.post("/api/v1/auth/logout")
    assert rejected.status_code == 403

    csrf = client.cookies["multi_csrf"]
    logged_out = await client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logged_out.status_code == 204
    assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_expired_session_is_rejected(client: AsyncClient) -> None:
    registered = await client.post("/api/v1/auth/register", json=USER)
    assert registered.status_code == 201
    async with SessionFactory() as db:
        stored = (await db.execute(select(Session))).scalar_one()
        stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()
    assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_login_error_does_not_enumerate_users(client: AsyncClient) -> None:
    await client.post("/api/v1/auth/register", json=USER)
    client.cookies.clear()
    wrong_password = await client.post(
        "/api/v1/auth/login",
        json={"email": USER["email"], "password": "wrong password value"},
    )
    missing_user = await client.post(
        "/api/v1/auth/login",
        json={"email": "missing@example.com", "password": "wrong password value"},
    )
    assert wrong_password.status_code == missing_user.status_code == 401
    assert wrong_password.json()["error"]["message"] == missing_user.json()["error"]["message"]


async def test_successful_login_includes_cors_headers(client: AsyncClient) -> None:
    await client.post("/api/v1/auth/register", json=USER)
    client.cookies.clear()
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": USER["email"], "password": USER["password"]},
        headers={"Origin": "http://testserver"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://testserver"
    assert response.headers["access-control-allow-credentials"] == "true"


def test_development_cors_accepts_local_preview_ports(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "app_env", "development")
    assert origin_is_allowed("http://localhost:3000")
    assert origin_is_allowed("http://127.0.0.1:2583")
    assert not origin_is_allowed("https://example.com")


def test_passwords_use_argon2id() -> None:
    encoded = hash_password(USER["password"])
    assert encoded.startswith("$argon2id$")
    assert verify_password(USER["password"], encoded)
