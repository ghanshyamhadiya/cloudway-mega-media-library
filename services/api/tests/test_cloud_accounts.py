import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.api.deps import get_mega_provider
from app.main import app
from app.models.cloud_account import CloudAccount, CloudCredential
from app.providers.base import (
    ConnectedIdentity,
    ConnectionHealth,
    ProviderCapabilities,
    RootItem,
)
from tests.conftest import SessionFactory

APP_PASSWORD = "safe-test-application-password"  # noqa: S105 - synthetic fixture
MEGA_PASSWORD = "synthetic-mega-password"  # noqa: S105 - synthetic fixture, never a real secret


class FakeMegaProvider:
    provider = "mega"
    capabilities = ProviderCapabilities(
        check_connection=True,
        disconnect=True,
        list_root=False,
    )

    def __init__(self) -> None:
        self.import_count = 0
        self.checked_sessions: list[str] = []
        self.disconnected_sessions: list[str] = []

    async def import_current_session(self, account_key: str) -> ConnectedIdentity:
        del account_key
        self.import_count += 1
        return ConnectedIdentity("mega@example.test", "fake-opaque-session")

    async def check_connection(self, session: str, account_key: str) -> ConnectionHealth:
        del account_key
        self.checked_sessions.append(session)
        return ConnectionHealth(healthy=True)

    async def disconnect(self, session: str, account_key: str) -> None:
        del account_key
        self.disconnected_sessions.append(session)

    async def list_root(self, session: str, account_key: str) -> list[RootItem]:
        del session, account_key
        return []


@pytest.fixture
async def fake_provider() -> AsyncIterator[FakeMegaProvider]:
    provider = FakeMegaProvider()
    app.dependency_overrides[get_mega_provider] = lambda: provider
    yield provider
    app.dependency_overrides.pop(get_mega_provider, None)


async def register(client: AsyncClient, email: str) -> str:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": APP_PASSWORD, "display_name": "Test User"},
    )
    assert response.status_code == 201
    return client.cookies["multi_csrf"]


async def connect(client: AsyncClient, csrf: str) -> object:
    return await client.post(
        "/api/v1/cloud-accounts/mega/connect",
        headers={"X-CSRF-Token": csrf},
        json={"display_name": "MEGA Main"},
    )


async def test_connect_persists_only_encrypted_session_and_safe_response(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    csrf = await register(client, "owner@example.test")
    response = await connect(client, csrf)

    assert response.status_code == 201
    body = response.json()
    assert body["provider"] == "mega"
    assert body["capabilities"] == {
        "check_connection": True,
        "disconnect": True,
        "list_root": False,
        "download": False,
        "streaming": False,
    }
    serialized = response.text.lower()
    assert "password" not in serialized
    assert "session" not in serialized
    assert "encrypted" not in serialized

    async with SessionFactory() as db:
        credential = (await db.execute(select(CloudCredential))).scalar_one()
        assert b"fake-opaque-session" not in credential.encrypted_payload
    assert fake_provider.import_count == 1


async def test_duplicate_connect_is_idempotent(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    csrf = await register(client, "owner@example.test")
    first = await connect(client, csrf)
    second = await connect(client, csrf)

    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    async with SessionFactory() as db:
        assert await db.scalar(select(func.count()).select_from(CloudAccount)) == 1
        credential = (await db.execute(select(CloudCredential))).scalar_one()
        assert credential.credential_version == 2


async def test_alias_can_be_renamed_and_is_exact_case_unique_per_user(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    csrf = await register(client, "owner@example.test")
    account_id = (await connect(client, csrf)).json()["id"]

    renamed = await client.patch(
        f"/api/v1/cloud-accounts/{account_id}",
        headers={"X-CSRF-Token": csrf},
        json={"display_name": "Movies"},
    )
    assert renamed.status_code == 200 and renamed.json()["display_name"] == "Movies"

    async with SessionFactory() as db:
        owner_id = (await db.execute(select(CloudAccount.user_id))).scalar_one()
        second_id = uuid.uuid4()
        db.add(
            CloudAccount(
                id=second_id,
                user_id=owner_id,
                provider="mega",
                display_name="Archive",
                provider_account_id="archive@example.test",
                status="connected",
                enabled=True,
            )
        )
        await db.commit()

    duplicate = await client.patch(
        f"/api/v1/cloud-accounts/{second_id}",
        headers={"X-CSRF-Token": csrf},
        json={"display_name": "Movies"},
    )
    assert duplicate.status_code == 409

    different_case = await client.patch(
        f"/api/v1/cloud-accounts/{second_id}",
        headers={"X-CSRF-Token": csrf},
        json={"display_name": "movies"},
    )
    assert different_case.status_code == 200
    assert different_case.json()["display_name"] == "movies"


async def test_connect_assigns_a_free_alias_when_the_default_is_taken(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    """Every MEGA account is offered the same default alias.

    Connecting a second one used to hit the per-user unique constraint and fail
    with a database error instead of simply picking the next free name.
    """
    csrf = await register(client, "owner@example.test")
    first = await connect(client, csrf)
    assert first.status_code == 201 and first.json()["display_name"] == "MEGA Main"

    async with SessionFactory() as db:
        owner_id = (await db.execute(select(CloudAccount.user_id))).scalar_one()
        db.add(
            CloudAccount(
                id=uuid.uuid4(),
                user_id=owner_id,
                provider="mega",
                display_name="MEGA Main (2)",
                provider_account_id="second@example.test",
                status="connected",
                enabled=True,
            )
        )
        await db.commit()

    # A different MEGA account asking for the same alias gets the next free one.
    class OtherAccountProvider(FakeMegaProvider):
        async def import_current_session(self, account_key: str) -> ConnectedIdentity:
            del account_key
            return ConnectedIdentity("third@example.test", "fake-opaque-session")

    app.dependency_overrides[get_mega_provider] = lambda: OtherAccountProvider()
    try:
        third = await connect(client, csrf)
    finally:
        app.dependency_overrides[get_mega_provider] = lambda: fake_provider

    assert third.status_code == 201
    assert third.json()["display_name"] == "MEGA Main (3)"

    listed = await client.get("/api/v1/cloud-accounts")
    assert sorted(account["display_name"] for account in listed.json()) == [
        "MEGA Main",
        "MEGA Main (2)",
        "MEGA Main (3)",
    ]


async def test_health_check_decrypts_transient_session(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    csrf = await register(client, "owner@example.test")
    account_id = (await connect(client, csrf)).json()["id"]

    response = await client.post(
        f"/api/v1/cloud-accounts/{account_id}/test", headers={"X-CSRF-Token": csrf}
    )

    assert response.status_code == 200
    assert response.json()["status"] == "connected"
    assert response.json()["last_checked_at"] is not None
    assert fake_provider.checked_sessions == ["fake-opaque-session"]


async def test_disconnect_logs_out_then_removes_metadata(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    csrf = await register(client, "owner@example.test")
    account_id = (await connect(client, csrf)).json()["id"]

    response = await client.delete(
        f"/api/v1/cloud-accounts/{account_id}", headers={"X-CSRF-Token": csrf}
    )

    assert response.status_code == 204
    assert fake_provider.disconnected_sessions == ["fake-opaque-session"]
    async with SessionFactory() as db:
        assert await db.scalar(select(func.count()).select_from(CloudAccount)) == 0
        assert await db.scalar(select(func.count()).select_from(CloudCredential)) == 0


async def test_all_account_routes_enforce_ownership(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    owner_csrf = await register(client, "owner@example.test")
    account_id = (await connect(client, owner_csrf)).json()["id"]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        other_csrf = await register(other, "other@example.test")
        assert (await other.get("/api/v1/cloud-accounts")).json() == []
        assert (await other.get(f"/api/v1/cloud-accounts/{account_id}")).status_code == 404
        tested = await other.post(
            f"/api/v1/cloud-accounts/{account_id}/test",
            headers={"X-CSRF-Token": other_csrf},
        )
        deleted = await other.delete(
            f"/api/v1/cloud-accounts/{account_id}",
            headers={"X-CSRF-Token": other_csrf},
        )
        assert tested.status_code == deleted.status_code == 404


async def test_unexpected_provider_failure_returns_safe_cors_response() -> None:
    class BrokenMegaProvider(FakeMegaProvider):
        async def import_current_session(self, account_key: str) -> ConnectedIdentity:
            del account_key
            raise RuntimeError("synthetic provider failure")

    provider = BrokenMegaProvider()
    app.dependency_overrides[get_mega_provider] = lambda: provider
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://testserver",
            headers={"Origin": "http://testserver"},
        ) as isolated:
            csrf = await register(isolated, "failure@example.test")
            response = await connect(isolated, csrf)
            assert response.status_code == 500
            assert response.headers["access-control-allow-origin"] == "http://testserver"
            assert response.json()["error"]["code"] == "INTERNAL_ERROR"
            assert "synthetic" not in response.text
    finally:
        app.dependency_overrides.pop(get_mega_provider, None)


class FakePasswordLoginProvider(FakeMegaProvider):
    def __init__(self) -> None:
        super().__init__()
        self.logins: list[tuple[str, str, str]] = []

    async def connect_with_password(
        self, email: str, password: str, account_key: str
    ) -> ConnectedIdentity:
        self.logins.append((email, password, account_key))
        return ConnectedIdentity(email, "fake-direct-login-session")


async def test_direct_password_login_never_persists_or_returns_the_password(
    client: AsyncClient,
) -> None:
    provider = FakePasswordLoginProvider()
    app.dependency_overrides[get_mega_provider] = lambda: provider
    try:
        csrf = await register(client, "owner@example.test")
        payload = {
            "display_name": "MEGA Container",
            "email": "MEGA-Test@Example.Test",
            "password": MEGA_PASSWORD,
        }
        response = await client.post(
            "/api/v1/cloud-accounts/mega/connect",
            headers={"X-CSRF-Token": csrf},
            json=payload,
        )
        repeated = await client.post(
            "/api/v1/cloud-accounts/mega/connect",
            headers={"X-CSRF-Token": csrf},
            json=payload,
        )
    finally:
        app.dependency_overrides.pop(get_mega_provider, None)

    assert response.status_code == repeated.status_code == 201
    assert response.json()["provider_account_id"] == "mega-test@example.test"
    assert repeated.json()["id"] == response.json()["id"]
    assert MEGA_PASSWORD not in response.text
    assert provider.import_count == 0
    assert len(provider.logins) == 2
    for email, password, account_key in provider.logins:
        assert (email, password) == ("mega-test@example.test", MEGA_PASSWORD)
        assert account_key == response.json()["id"]

    encoded = MEGA_PASSWORD.encode()
    async with SessionFactory() as db:
        credential = (await db.execute(select(CloudCredential))).scalar_one()
        assert encoded not in credential.encrypted_payload
        account = (await db.execute(select(CloudAccount))).scalar_one()
        for column in account.__table__.columns:
            value = getattr(account, column.name)
            assert not isinstance(value, str) or MEGA_PASSWORD not in value


async def test_import_flow_is_used_when_password_is_absent(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    csrf = await register(client, "owner@example.test")
    response = await connect(client, csrf)

    assert response.status_code == 201
    assert fake_provider.import_count == 1


async def test_password_login_falls_back_to_import_when_unsupported(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    csrf = await register(client, "owner@example.test")
    response = await client.post(
        "/api/v1/cloud-accounts/mega/connect",
        headers={"X-CSRF-Token": csrf},
        json={
            "display_name": "MEGA Main",
            "email": "mega-test@example.test",
            "password": MEGA_PASSWORD,
        },
    )

    assert response.status_code == 201
    assert fake_provider.import_count == 1


async def test_connect_rejects_invalid_email(
    client: AsyncClient, fake_provider: FakeMegaProvider
) -> None:
    csrf = await register(client, "owner@example.test")
    response = await client.post(
        "/api/v1/cloud-accounts/mega/connect",
        headers={"X-CSRF-Token": csrf},
        json={"display_name": "MEGA Main", "email": "not-an-email", "password": MEGA_PASSWORD},
    )

    assert response.status_code == 422
    assert MEGA_PASSWORD not in response.text


async def test_mutations_require_csrf(client: AsyncClient, fake_provider: FakeMegaProvider) -> None:
    csrf = await register(client, "owner@example.test")
    rejected_connect = await client.post(
        "/api/v1/cloud-accounts/mega/connect",
        json={"display_name": "MEGA Main"},
    )
    assert rejected_connect.status_code == 403

    account_id = (await connect(client, csrf)).json()["id"]
    assert (await client.post(f"/api/v1/cloud-accounts/{account_id}/test")).status_code == 403
    assert (await client.delete(f"/api/v1/cloud-accounts/{account_id}")).status_code == 403
