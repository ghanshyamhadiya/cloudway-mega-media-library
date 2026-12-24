import json

import httpx
import pytest

from app.providers.base import (
    ProviderAuthenticationError,
    ProviderSessionError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.providers.mega_service import (
    MegaServiceProvider,
    close_service_providers,
    get_service_provider,
)

BASE_URL = "http://mega.internal:8100"
ACCOUNT_KEY = "11111111-1111-1111-1111-111111111111:mega:login"
EMAIL = "mega-test@example.test"
PASSWORD = "synthetic-container-password"  # noqa: S105 - synthetic fixture, never a real secret
SESSION = "synthetic-opaque-session-token"


def provider(handler: object, timeout_seconds: float = 30.0) -> MegaServiceProvider:
    transport = httpx.MockTransport(handler)  # type: ignore[arg-type]
    return MegaServiceProvider(
        base_url=BASE_URL, timeout_seconds=timeout_seconds, transport=transport
    )


async def test_dependency_factory_reuses_provider_and_shutdown_resets_it() -> None:
    first = get_service_provider(BASE_URL, 30)
    assert get_service_provider(BASE_URL, 30) is first
    assert first._shared_streaming
    client = await first._acquire_stream_client("first")
    await first._release_stream_client("first", client)
    await close_service_providers()
    assert client.is_closed
    assert get_service_provider(BASE_URL, 30) is not first
    await close_service_providers()


async def test_stream_client_reuse_account_isolation_and_shutdown() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"cached-client-data")

    instance = MegaServiceProvider(BASE_URL, 30, httpx.MockTransport(handle), shared_streaming=True)
    try:
        for account in ("first", "first", "second"):
            async with instance.content_stream(SESSION, account, "/video", 0, 18) as chunks:
                assert b"".join([chunk async for chunk in chunks]) == b"cached-client-data"
            assert instance._stream_clients[account][1] == 0
        clients = [client for client, _users in instance._stream_clients.values()]
        assert len(clients) == 2
        assert all(not client.is_closed for client in clients)
        assert [json.loads(request.content)["account_key"] for request in seen] == [
            "first",
            "first",
            "second",
        ]
    finally:
        await instance.aclose()
    assert all(client.is_closed for client in clients)


async def test_concurrent_streams_share_client_but_keep_separate_leases() -> None:
    instance = MegaServiceProvider(
        BASE_URL,
        30,
        httpx.MockTransport(lambda _: httpx.Response(200, content=b"data")),
        shared_streaming=True,
    )
    try:
        async with instance.content_stream(SESSION, "first", "/video") as first:
            async with instance.content_stream(SESSION, "first", "/video") as second:
                client, users = instance._stream_clients["first"]
                assert users == 2
                assert b"".join([chunk async for chunk in second]) == b"data"
            assert instance._stream_clients["first"] == (client, 1)
            assert not client.is_closed
            assert b"".join([chunk async for chunk in first]) == b"data"
        assert instance._stream_clients["first"] == (client, 0)
    finally:
        await instance.aclose()


async def test_stream_failure_releases_pool_lease() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    instance = MegaServiceProvider(BASE_URL, 30, httpx.MockTransport(handle), shared_streaming=True)
    try:
        with pytest.raises(ProviderTimeoutError):
            async with instance.content_stream(SESSION, "first", "/video"):
                pass
        assert instance._stream_clients["first"][1] == 0
        assert not instance._stream_clients["first"][0].is_closed
    finally:
        await instance.aclose()


async def test_connect_parses_identity_and_session_and_posts_password_in_body() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"provider_account_id": "MEGA-Test@Example.Test", "session": SESSION},
        )

    identity = await provider(handler).connect_with_password(EMAIL, PASSWORD, ACCOUNT_KEY)

    assert identity.provider_account_id == "mega-test@example.test"
    assert identity.session == SESSION
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/connect"
    assert json.loads(request.content.decode()) == {
        "account_key": ACCOUNT_KEY,
        "email": EMAIL,
        "password": PASSWORD,
    }
    # The password must travel in the JSON body only, never in the URL.
    assert PASSWORD not in str(request.url)
    assert request.url.query == b""


async def test_connect_maps_unauthorized_to_authentication_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(401, json={"detail": "MEGA authentication failed"})

    with pytest.raises(ProviderAuthenticationError):
        await provider(handler).connect_with_password(EMAIL, PASSWORD, ACCOUNT_KEY)


async def test_connect_maps_timeout_to_timeout_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    with pytest.raises(ProviderTimeoutError):
        await provider(handler).connect_with_password(EMAIL, PASSWORD, ACCOUNT_KEY)


async def test_connect_maps_gateway_timeout_to_timeout_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(504, json={"detail": "timed out"})

    with pytest.raises(ProviderTimeoutError):
        await provider(handler).connect_with_password(EMAIL, PASSWORD, ACCOUNT_KEY)


async def test_connect_maps_service_unavailable_to_unavailable_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(503, json={"detail": "unavailable"})

    with pytest.raises(ProviderUnavailableError):
        await provider(handler).connect_with_password(EMAIL, PASSWORD, ACCOUNT_KEY)


async def test_connect_maps_connection_error_to_unavailable_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("synthetic connection failure", request=request)

    with pytest.raises(ProviderUnavailableError):
        await provider(handler).connect_with_password(EMAIL, PASSWORD, ACCOUNT_KEY)


async def test_connect_rejects_empty_identity() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, json={"provider_account_id": "", "session": ""})

    with pytest.raises(ProviderAuthenticationError):
        await provider(handler).connect_with_password(EMAIL, PASSWORD, ACCOUNT_KEY)


async def test_connect_rejects_unparseable_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, text="not json")

    with pytest.raises(ProviderUnavailableError):
        await provider(handler).connect_with_password(EMAIL, PASSWORD, ACCOUNT_KEY)


async def test_check_connection_reports_healthy_session() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"healthy": True})

    health = await provider(handler).check_connection(SESSION, ACCOUNT_KEY)

    assert health.healthy is True
    assert str(seen[0].url) == f"{BASE_URL}/check"
    assert json.loads(seen[0].content.decode()) == {
        "account_key": ACCOUNT_KEY,
        "session": SESSION,
    }
    assert SESSION not in str(seen[0].url)


async def test_check_connection_unhealthy_requires_reauthentication() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, json={"healthy": False})

    with pytest.raises(ProviderSessionError):
        await provider(handler).check_connection(SESSION, ACCOUNT_KEY)


async def test_disconnect_posts_logout() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    instance = MegaServiceProvider(
        BASE_URL, 30, httpx.MockTransport(handler), shared_streaming=True
    )
    client = await instance._acquire_stream_client(ACCOUNT_KEY)
    await instance._release_stream_client(ACCOUNT_KEY, client)
    await instance.disconnect(SESSION, ACCOUNT_KEY)
    assert client.is_closed and ACCOUNT_KEY not in instance._stream_clients

    assert str(seen[0].url) == f"{BASE_URL}/logout"
    assert json.loads(seen[0].content.decode()) == {
        "account_key": ACCOUNT_KEY,
        "session": SESSION,
    }


async def test_listing_and_streaming_are_normalized_and_keep_session_in_json_body() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/list":
            return httpx.Response(
                200,
                json=[
                    {
                        "provider_id": "abc123",
                        "name": "Movie name.mp4",
                        "path": "/Movie name.mp4",
                        "parent_path": None,
                        "is_folder": False,
                        "size_bytes": 5,
                        "modified_at": "2026-08-14T10:00:00+00:00",
                        "mime_type": "video/mp4",
                    }
                ],
            )
        return httpx.Response(200, content=b"hello")

    adapter = provider(handler)
    items = await adapter.list_root(SESSION, ACCOUNT_KEY)
    assert items[0].name == "Movie name.mp4"
    assert items[0].size_bytes == 5
    async with adapter.content_stream(SESSION, ACCOUNT_KEY, items[0].path, 1, 3) as chunks:
        assert b"".join([chunk async for chunk in chunks]) == b"hello"

    assert adapter.capabilities.list_root is True
    assert adapter.capabilities.list_folder is True
    assert adapter.capabilities.download is True
    assert adapter.capabilities.streaming is True
    assert all(SESSION not in str(request.url) for request in seen)
    assert all(request.url.query == b"" for request in seen)
    assert all(json.loads(request.content)["session"] == SESSION for request in seen)
    with pytest.raises(ProviderUnavailableError):
        await adapter.import_current_session(ACCOUNT_KEY)
