"""Rate limiting, concurrent-sync refusal and security headers."""

import uuid

from httpx import AsyncClient

from app.api.v1 import files as files_api
from app.services import rate_limit
from app.services.rate_limit import SlidingWindowLimiter
from tests.test_files import ReadProvider, read_provider, setup_account

__all__ = ["read_provider"]  # pytest fixture, imported for these tests

USER = {
    "email": "limited@example.com",
    "password": "correct horse battery staple",
    "display_name": "Limited",
}


def test_the_limiter_forgets_hits_outside_its_window() -> None:
    now = [0.0]
    limiter = SlidingWindowLimiter(limit=2, window_seconds=10, clock=lambda: now[0])
    limiter.hit("a")
    limiter.hit("a")
    assert limiter.retry_after("a") == 10
    assert limiter.retry_after("b") is None
    now[0] = 10.5
    assert limiter.retry_after("a") is None


def test_the_limiter_bounds_its_memory() -> None:
    limiter = SlidingWindowLimiter(limit=3, window_seconds=60, max_keys=2)
    for key in ("a", "b", "c"):
        limiter.hit(key)
    assert limiter.retry_after("a") is None  # evicted as least recently used
    assert len(limiter._hits) == 2


async def test_repeated_failed_logins_are_throttled_with_retry_after(client: AsyncClient) -> None:
    await client.post("/api/v1/auth/register", json=USER)
    wrong = {"email": USER["email"], "password": "wrong password value"}
    for _ in range(rate_limit.login_failures_by_email.limit):
        assert (await client.post("/api/v1/auth/login", json=wrong)).status_code == 401

    blocked = await client.post("/api/v1/auth/login", json=wrong)
    correct = await client.post(
        "/api/v1/auth/login", json={"email": USER["email"], "password": USER["password"]}
    )

    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    assert int(blocked.headers["retry-after"]) > 0
    # Even the right password waits: otherwise the limit tells a guesser when
    # a guess was correct.
    assert correct.status_code == 429


async def test_a_successful_login_clears_earlier_failures(client: AsyncClient) -> None:
    await client.post("/api/v1/auth/register", json=USER)
    wrong = {"email": USER["email"], "password": "wrong password value"}
    for _ in range(rate_limit.login_failures_by_email.limit - 1):
        await client.post("/api/v1/auth/login", json=wrong)
    good = {"email": USER["email"], "password": USER["password"]}
    assert (await client.post("/api/v1/auth/login", json=good)).status_code == 200

    assert (await client.post("/api/v1/auth/login", json=wrong)).status_code == 401


async def test_registrations_are_throttled_per_address(client: AsyncClient) -> None:
    for index in range(rate_limit.registrations_by_ip.limit):
        await client.post(
            "/api/v1/auth/register", json={**USER, "email": f"user{index}@example.com"}
        )

    response = await client.post(
        "/api/v1/auth/register", json={**USER, "email": "one-more@example.com"}
    )

    assert response.status_code == 429


async def test_a_second_sync_of_the_same_account_is_refused(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account_id = await setup_account(client)
    files_api._syncs_running.add(uuid.UUID(account_id))

    response = await client.post(
        f"/api/v1/cloud-accounts/{account_id}/sync", headers={"X-CSRF-Token": csrf}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"


async def test_a_finished_sync_releases_the_account(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account_id = await setup_account(client)
    headers = {"X-CSRF-Token": csrf}

    first = await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers=headers)
    again = await client.post(f"/api/v1/cloud-accounts/{account_id}/sync", headers=headers)

    assert first.status_code == 200
    assert again.status_code == 200
    assert files_api._syncs_running == set()


async def test_api_responses_carry_security_headers(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "strict-transport-security" not in response.headers  # production only
