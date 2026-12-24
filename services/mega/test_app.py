import asyncio
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import app as mega


@pytest.fixture(autouse=True)
def isolated_pools(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(mega, "_verified_sessions", {})
    monkeypatch.setattr(mega, "_webdav_urls", {})
    monkeypatch.setattr(mega, "_content_clients", {})
    yield

    async def close() -> None:
        async with mega.lifespan(mega.app):
            pass

    asyncio.run(close())


class MockStream(httpx.AsyncByteStream):
    def __init__(self, content: bytes) -> None:
        self.content = content

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self.content


@pytest.fixture
def warm_bridge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[SimpleNamespace]:
    state = SimpleNamespace(
        now=100.0, commands=[], clients=[], requests=[], faults=[], authenticated=True
    )

    async def run(command: str, *args: str, **kwargs: object) -> mega.CommandResult:
        state.commands.append(command)
        if command == "mega-whoami":
            return mega.CommandResult(
                0 if state.authenticated else 1,
                "user@example.test" if state.authenticated else "",
                "",
            )
        if command == "mega-login":
            return mega.CommandResult(1, "", "")
        if command == "mega-logout" and getattr(state, "logout_failed", False):
            return mega.CommandResult(1, "", "synthetic-session")
        if command == "mega-webdav":
            return mega.CommandResult(
                0, "http://127.0.0.1:43123/capability/file.mp4", ""
            )
        return mega.CommandResult(0, "", "")

    async def handle(request: httpx.Request) -> httpx.Response:
        state.requests.append(request)
        if state.faults:
            fault = state.faults.pop(0)
            if fault == "connect":
                raise httpx.ConnectError(
                    "synthetic connection failure", request=request
                )
            return httpx.Response(fault, stream=MockStream(b""))
        start, end = map(int, request.headers["range"][6:].split("-"))
        return httpx.Response(
            206,
            headers={
                "Content-Length": str(end - start + 1),
                "Content-Range": f"bytes {start}-{end}/1000",
            },
            stream=MockStream(b"x" * (end - start + 1)),
        )

    def client() -> httpx.AsyncClient:
        value = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        state.clients.append(value)
        return value

    monkeypatch.setattr(mega, "time", SimpleNamespace(monotonic=lambda: state.now))
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(mega, "run_command", run)
    monkeypatch.setattr(mega, "create_content_client", client)
    state.payload = {
        "account_key": "warm",
        "session": "synthetic-session",
        "path": "/file.mp4",
        "offset": 0,
        "length": 8,
    }
    with TestClient(mega.app) as api:
        state.api = api
        yield state
    assert all(client.is_closed for client in state.clients)
    assert not mega._content_clients


def test_warm_cache_expiry_and_session_path_account_isolation(
    warm_bridge: SimpleNamespace,
) -> None:
    state = warm_bridge

    def read(**changes: object) -> None:
        response = state.api.post("/content", json={**state.payload, **changes})
        assert response.status_code == 200 and response.content == b"x" * 8

    read()
    read(offset=8)
    assert (
        state.commands.count("mega-whoami") == state.commands.count("mega-webdav") == 1
    )
    assert len(state.clients) == 1 and not state.clients[0].is_closed
    state.now += mega.AUTH_CACHE_SECONDS + 1
    read(offset=16)
    assert state.commands.count("mega-whoami") == 2
    assert state.commands.count("mega-webdav") == 1
    state.now += mega.WEBDAV_CACHE_SECONDS + 1
    read(offset=24)
    assert state.commands.count("mega-webdav") == 2
    read(session="changed-session")
    assert state.commands.count("mega-whoami") == 4
    assert state.commands.count("mega-webdav") == 3
    read(session="changed-session", path="/another.mp4")
    assert state.commands.count("mega-webdav") == 4
    read(account_key="other")
    assert state.commands.count("mega-whoami") == 5
    assert len(state.clients) == 2
    assert "synthetic-session" not in repr(mega._webdav_urls)


@pytest.mark.parametrize("fault", [404, 403, "connect"])
def test_stale_endpoint_is_recreated_once(
    warm_bridge: SimpleNamespace, fault: int | str
) -> None:
    state = warm_bridge
    state.api.post("/content", json=state.payload)
    state.faults.append(fault)
    response = state.api.post("/content", json=state.payload)
    assert response.status_code == 200 and response.content == b"x" * 8
    assert len(state.requests) == 3
    assert state.commands.count("mega-webdav") == 2
    assert len(state.clients) == 1


def test_retry_is_bounded_and_failed_capability_is_invalidated(
    warm_bridge: SimpleNamespace,
) -> None:
    state = warm_bridge
    state.faults.extend([404, 404])
    assert state.api.post("/content", json=state.payload).status_code == 502
    assert len(state.requests) == 2
    assert not mega._webdav_urls and not mega._verified_sessions
    assert not mega._account_locks["warm"].locked()


def test_auth_failure_never_reuses_verified_session(
    warm_bridge: SimpleNamespace,
) -> None:
    state = warm_bridge
    state.api.post("/content", json=state.payload)
    state.authenticated = False
    state.faults.append(401)
    assert state.api.post("/content", json=state.payload).status_code == 401
    assert not mega._webdav_urls and not mega._verified_sessions


def test_check_bypasses_auth_ttl_and_logout_invalidates(
    warm_bridge: SimpleNamespace,
) -> None:
    state = warm_bridge
    state.api.post("/content", json=state.payload)
    assert state.api.post("/check", json=state.payload).json()["healthy"]
    assert state.commands.count("mega-whoami") == 2
    assert state.api.post("/logout", json=state.payload).status_code == 204
    assert not mega._webdav_urls and not mega._verified_sessions
    assert state.clients[0].is_closed and not mega._content_clients


def test_failed_logout_returns_a_retryable_error(warm_bridge: SimpleNamespace) -> None:
    state = warm_bridge
    state.logout_failed = True
    response = state.api.post("/logout", json=state.payload)
    assert response.status_code == 502
    assert "synthetic-session" not in response.text
    assert state.commands[-1] == "mega-quit"
    assert not mega._verified_sessions
    state.logout_failed = False
    assert state.api.post("/logout", json=state.payload).status_code == 204


def test_shutdown_closes_pooled_clients(warm_bridge: SimpleNamespace) -> None:
    state = warm_bridge
    state.api.post("/content", json=state.payload)
    assert not state.clients[0].is_closed


def test_url_cache_is_bounded(
    warm_bridge: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mega, "MAX_CACHED_URLS", 2)
    for index in range(4):
        assert (
            warm_bridge.api.post(
                "/content", json={**warm_bridge.payload, "path": f"/{index}.mp4"}
            ).status_code
            == 200
        )
    assert len(mega._webdav_urls) == 2


def test_cancelled_body_releases_lease_without_closing_shared_client(
    warm_bridge: SimpleNamespace,
) -> None:
    state = warm_bridge

    async def run() -> None:
        payload = mega.ContentRequest(**state.payload)
        response = await mega.content(payload)
        home = mega.account_home(payload.account_key)
        client, users = mega._content_clients[home]
        assert users == 1
        iterator = response.body_iterator
        assert await anext(iterator) == b"x" * 8
        await iterator.aclose()
        assert mega._content_clients[home][1] == 0
        assert not client.is_closed
        assert not mega._account_locks[payload.account_key].locked()

    asyncio.run(run())


def test_busy_client_is_not_evicted_and_idle_client_is_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(mega, "MAX_CONTENT_CLIENTS", 1)

    async def run() -> None:
        first = await mega.borrow_content_client(tmp_path / "first")
        with pytest.raises(mega.HTTPException) as error:
            await mega.borrow_content_client(tmp_path / "second")
        assert error.value.status_code == 503
        assert not first.is_closed
        mega.release_content_client(tmp_path / "first", first)
        second = await mega.borrow_content_client(tmp_path / "second")
        assert first.is_closed and not second.is_closed
        await second.aclose()

    asyncio.run(run())


SAMPLE = """MEGAcmd server ready
FLAGS VERS      SIZE             DATE          HANDLE NAME
dep-    -            - 2026-07-26T08:40:13 H:T3xjCaRT Folder with spaces
----    1          123 2026-07-27T09:41:14 H:File1234 video clip.mp4
"""


def test_parser_preserves_names_and_builds_root_and_nested_paths() -> None:
    root = mega.parse_list_output(SAMPLE, "/")
    nested = mega.parse_list_output(SAMPLE, "/Parent folder")
    assert root[0].is_folder and root[0].path == "/Folder with spaces"
    assert root[0].size_bytes is None and root[0].parent_path is None
    assert root[1].name == "video clip.mp4" and root[1].size_bytes == 123
    assert nested[1].path == "/Parent folder/video clip.mp4"
    assert nested[1].parent_path == "/Parent folder"


def test_parser_rejects_malformed_rows() -> None:
    for row in (
        "x--- 1 10 2026-01-01T00:00:00 H:a bad",
        "---- 1 - 2026-01-01T00:00:00 H:a bad",
        "---- 1 -10 2026-01-01T00:00:00 H:a bad",
        "---- 1 10 not-a-date H:a bad",
        "---- 1 10 2026-01-01T00:00:00 nope bad",
    ):
        try:
            mega.parse_list_output(row, "/")
        except ValueError:
            continue
        raise AssertionError(f"row should be rejected: {row}")


def test_list_endpoint_uses_isolated_login_and_command(
    monkeypatch: object, tmp_path: Path
) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []
    logged_in = False

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        nonlocal logged_in
        del kwargs
        calls.append((command, args))
        if command == "mega-login":
            logged_in = True
        if command == "mega-whoami":
            return mega.CommandResult(
                0 if logged_in else 1,
                "Account e-mail: account@example.test\n" if logged_in else "",
                "",
            )
        if command == "mega-ls":
            return mega.CommandResult(0, SAMPLE, "")
        return mega.CommandResult(0, "", "")

    monkeypatch.setattr(mega, "run_command", fake_run)  # type: ignore[attr-defined]
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)  # type: ignore[attr-defined]
    response = TestClient(mega.app).post(
        "/list",
        json={"account_key": "account", "session": "mock-session", "path": "/"},
    )
    assert response.status_code == 200
    assert any(
        call[0] == "mega-login" and call[1] == ("mock-session",) for call in calls
    )
    listing = next(call for call in calls if call[0] == "mega-ls")
    assert listing[1][-1] == "/"
    assert all(call[0] != "mega-quit" for call in calls)


def test_redaction_removes_secrets_without_shortening_parsed_output() -> None:
    """Truncating stdout corrupts listings.

    A cut mid-row fails to parse, and a cut on a line boundary is worse: the
    folder silently appears to contain fewer files than it does.
    """
    listing = "".join(
        f"----    1   {1000 + index} 2026-07-31T03:43:29 H:handle{index:04d}"
        f" {'name ' * 40}{index}.mp4\n"
        for index in range(200)
    )
    body = f"FLAGS VERS      SIZE             DATE          HANDLE NAME\n{listing}"
    assert len(body) > mega.MAX_OUTPUT_CHARS

    redacted = mega.redact(f"resuming secret-session\n{body}", ("secret-session",))
    assert "secret-session" not in redacted and mega.REDACTION in redacted
    assert len(mega.parse_list_output(redacted, "/Folder")) == 200

    # Logging keeps its bound and drops identifiers.
    trimmed = mega.trim_for_log(
        f"failed for owner@example.test at http://127.0.0.1:1/x {body}"
    )
    assert len(trimmed) <= mega.MAX_OUTPUT_CHARS
    assert "owner@example.test" not in trimmed and "127.0.0.1" not in trimmed


def test_list_returns_every_row_of_a_listing_larger_than_the_log_bound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rows = [
        f"----    1   {2_000_000 + index} 2026-07-31T03:43:29 H:handle{index:04d}"
        f" {'Very Long Release Name ' * 8}{index}.mp4"
        for index in range(120)
    ]
    listing = (
        "/Folder: \nFLAGS VERS      SIZE             DATE          HANDLE NAME\n"
        + "\n".join(rows)
        + "\n"
    )
    assert len(listing) > mega.MAX_OUTPUT_CHARS

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del args, kwargs
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-ls":
            return mega.CommandResult(0, listing, "")
        return mega.CommandResult(0, "", "")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    response = TestClient(mega.app).post(
        "/list",
        json={
            "account_key": "big-folder",
            "session": "mock-session",
            "path": "/Folder",
        },
    )

    assert response.status_code == 200
    assert len(response.json()) == 120
    assert response.json()[-1]["name"].endswith("119.mp4")


def test_run_command_rejects_an_oversized_reply_instead_of_truncating(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import asyncio

    class HugeProcess:
        returncode = 0

        async def communicate(self, input: bytes | None = None) -> tuple[bytes, bytes]:
            del input
            return b"x" * (mega.MAX_COMMAND_OUTPUT_BYTES + 1), b""

    async def fake_exec(*args: object, **kwargs: object) -> HugeProcess:
        del args, kwargs
        return HugeProcess()

    monkeypatch.setattr(mega.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    async def exercise() -> None:
        with pytest.raises(mega.HTTPException) as error:
            await mega.run_command("mega-ls", home=tmp_path)
        assert error.value.status_code == 502

    asyncio.run(exercise())


def test_image_sniffing_accepts_known_formats_and_rejects_other_payloads() -> None:
    assert mega.sniff_image_type(b"RIFF\x24\x13\x00\x00WEBPVP8X") == "image/webp"
    assert mega.sniff_image_type(b"\xff\xd8\xff\xe0somejpeg") == "image/jpeg"
    assert mega.sniff_image_type(b"\x89PNG\r\n\x1a\nrest") == "image/png"
    assert mega.sniff_image_type(b"GIF89a\x00") == "image/gif"
    for payload in (
        b"",
        b"RIFF\x00\x00\x00\x00AVI ",
        b"<html>",
        b"MZ\x90\x00",
        b"\x00" * 16,
    ):
        assert mega.sniff_image_type(payload) is None


def test_thumbnail_prefers_stored_image_falls_back_and_reports_absence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    available: set[str] = {"mega-preview"}
    calls: list[tuple[str, tuple[str, ...]]] = []

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del kwargs
        calls.append((command, args))
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command in {"mega-thumbnail", "mega-preview"}:
            if command not in available:
                return mega.CommandResult(1, "", "not found")
            Path(args[-1]).write_bytes(b"RIFF\x10\x00\x00\x00WEBPVP8Ximage")
            return mega.CommandResult(0, "saved", "")
        return mega.CommandResult(0, "", "")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)
    client = TestClient(mega.app)
    body = {
        "account_key": "thumbs",
        "session": "mock-session",
        "path": "/Media/clip.mp4",
    }

    # Thumbnail is tried first; the larger preview is the documented fallback.
    fallback = client.post("/thumbnail", json=body)
    assert fallback.status_code == 200
    assert fallback.headers["content-type"] == "image/webp"
    assert fallback.headers["x-mega-image-source"] == "preview"
    assert [
        call[0]
        for call in calls
        if call[0].startswith("mega-t") or "preview" in call[0]
    ] == [
        "mega-thumbnail",
        "mega-preview",
    ]

    available.add("mega-thumbnail")
    calls.clear()
    preferred = client.post("/thumbnail", json={**body, "prefer_preview": True})
    assert preferred.headers["x-mega-image-source"] == "preview"

    available.clear()
    absent = client.post("/thumbnail", json=body)
    assert absent.status_code == 404

    # Temporary files must never accumulate in the account home.
    leftovers = [path.name for path in tmp_path.rglob("image-*")]
    assert leftovers == []


def test_thumbnail_rejects_non_image_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del kwargs
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command in {"mega-thumbnail", "mega-preview"}:
            Path(args[-1]).write_bytes(b"<!doctype html><html>error page</html>")
            return mega.CommandResult(0, "saved", "")
        return mega.CommandResult(0, "", "")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)
    response = TestClient(mega.app).post(
        "/thumbnail",
        json={"account_key": "thumbs", "session": "mock-session", "path": "/x.mp4"},
    )
    assert response.status_code == 404


def test_successful_connect_and_check_keep_account_server_alive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del kwargs
        calls.append((command, args))
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-session":
            return mega.CommandResult(0, "mock-session-token-12345\n", "")
        return mega.CommandResult(0, "", "")

    async def unexpected_stop(home: Path) -> None:
        del home
        raise AssertionError("successful operations must preserve the account server")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "stop_server", unexpected_stop)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    client = TestClient(mega.app)
    connected = client.post(
        "/connect",
        json={
            "account_key": "persistent-account",
            "email": "account@example.test",
            "password": "mock-password",
        },
    )
    checked = client.post(
        "/check",
        json={
            "account_key": "persistent-account",
            "session": "mock-session-token-12345",
        },
    )

    assert connected.status_code == 200
    assert connected.json()["session"] == "mock-session-token-12345"
    assert checked.status_code == 200 and checked.json() == {"healthy": True}
    assert all(command != "mega-quit" for command, _ in calls)


@pytest.mark.parametrize(
    ("offset", "length", "expected_range", "upstream_status", "content_range", "body"),
    (
        (0, None, None, 200, None, b"complete file"),
        (0, 4096, "bytes=0-4095", 200, None, b"f" * 4096),
        (0, 1024, "bytes=0-1023", 206, "bytes 0-1023/4096", b"x" * 1024),
        (1024, None, "bytes=1024-", 206, "bytes 1024-2047/2048", b"y" * 1024),
    ),
)
def test_content_endpoint_streams_webdav_ranges_and_preserves_server(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    offset: int,
    length: int | None,
    expected_range: str | None,
    upstream_status: int,
    content_range: str | None,
    body: bytes,
) -> None:
    port = 43123
    commands: list[tuple[str, tuple[str, ...]]] = []
    stopped: list[Path] = []
    requests: list[httpx.Request] = []
    upstreams: list[httpx.Response] = []
    clients: list[httpx.AsyncClient] = []

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del kwargs
        commands.append((command, args))
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-webdav" and args[0] != "-d":
            return mega.CommandResult(
                0,
                f"Serving via webdav: http://127.0.0.1:{port}/secret-token/video.mp4\n",
                "",
            )
        return mega.CommandResult(0, "", "")

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        headers = {
            "Content-Type": "video/mp4",
            "Content-Length": str(len(body)),
            "Accept-Ranges": "bytes",
        }
        if content_range is not None:
            headers["Content-Range"] = content_range
        response = httpx.Response(
            upstream_status, headers=headers, stream=MockStream(body)
        )
        upstreams.append(response)
        return response

    def fake_client() -> httpx.AsyncClient:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        clients.append(client)
        return client

    async def fake_stop(home: Path) -> None:
        stopped.append(home)

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "allocate_loopback_port", lambda: port)
    monkeypatch.setattr(mega, "create_content_client", fake_client)
    monkeypatch.setattr(mega, "stop_server", fake_stop)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    account_key = f"account-{offset}-{length}"
    payload: dict[str, str | int] = {
        "account_key": account_key,
        "session": "mock-session",
        "path": "/video.mp4",
        "offset": offset,
    }
    if length is not None:
        payload["length"] = length
    response = TestClient(mega.app).post("/content", json=payload)

    assert response.status_code == 200
    assert response.content == body
    assert len(requests) == 1
    assert requests[0].method == "GET"
    assert requests[0].headers.get("range") == expected_range
    assert requests[0].url.host == "127.0.0.1" and requests[0].url.port == port
    assert ("mega-webdav", ("/video.mp4", f"--port={port}")) in commands
    assert ("mega-webdav", ("-d", "/video.mp4")) not in commands
    assert not stopped
    assert len(upstreams) == 1 and upstreams[0].is_closed
    assert len(clients) == 1 and not clients[0].is_closed
    assert not mega._account_locks[account_key].locked()


def test_repeated_content_ranges_reuse_persisted_webdav_endpoint(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    allocated_ports = iter((43123, 43124))
    served_port = 44000
    commands: list[tuple[str, tuple[str, ...]]] = []
    requested_ranges: list[str | None] = []

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del kwargs
        commands.append((command, args))
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-webdav":
            return mega.CommandResult(
                0,
                f"Serving via webdav: http://127.0.0.1:{served_port}/token/video.mp4\n",
                "",
            )
        return mega.CommandResult(0, "", "")

    async def handler(request: httpx.Request) -> httpx.Response:
        requested_ranges.append(request.headers.get("range"))
        offset = 0 if len(requested_ranges) == 1 else 1024 * 1024
        return httpx.Response(
            206,
            headers={
                "Content-Length": "1024",
                "Content-Range": f"bytes {offset}-{offset + 1023}/2097152",
            },
            stream=MockStream(b"x" * 1024),
        )

    def fake_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def unexpected_stop(home: Path) -> None:
        del home
        raise AssertionError("persistent account server must not be stopped")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "allocate_loopback_port", lambda: next(allocated_ports))
    monkeypatch.setattr(mega, "create_content_client", fake_client)
    monkeypatch.setattr(mega, "stop_server", unexpected_stop)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    client = TestClient(mega.app)
    payload = {
        "account_key": "repeated-ranges",
        "session": "mock-session",
        "path": "/video.mp4",
        "length": 1024,
    }
    first = client.post("/content", json={**payload, "offset": 0})
    second = client.post("/content", json={**payload, "offset": 1024 * 1024})

    assert first.status_code == second.status_code == 200
    assert len(first.content) == len(second.content) == 1024
    assert requested_ranges == ["bytes=0-1023", "bytes=1048576-1049599"]
    assert [args[-1] for command, args in commands if command == "mega-webdav"] == [
        "--port=43123",
    ]
    assert sum(command == "mega-whoami" for command, _args in commands) == 1
    assert all(("-d", "/video.mp4") != args for _, args in commands)
    assert not mega._account_locks["repeated-ranges"].locked()


def test_content_releases_account_lock_before_streaming_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Seeking issues several small ranges at once.

    Only the MEGAcmd command calls need serializing; holding the lock for whole
    transfers would make every range wait for the previous one to finish.
    """
    import asyncio

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del args, kwargs
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-webdav":
            return mega.CommandResult(
                0, "Serving via webdav: http://127.0.0.1:44000/token/video.mp4\n", ""
            )
        return mega.CommandResult(0, "", "")

    async def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            206,
            headers={"Content-Length": "1024", "Content-Range": "bytes 0-1023/2048"},
            stream=MockStream(b"x" * 1024),
        )

    async def unexpected_stop(home: Path) -> None:
        del home
        raise AssertionError("persistent account server must not be stopped")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "allocate_loopback_port", lambda: 43123)
    monkeypatch.setattr(
        mega,
        "create_content_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(mega, "stop_server", unexpected_stop)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    async def exercise() -> None:
        response = await mega.content(
            mega.ContentRequest(
                account_key="parallel-ranges",
                session="mock-session",
                path="/video.mp4",
                offset=0,
                length=1024,
            )
        )
        # The response exists but no byte has been read yet: the next range
        # request must already be able to acquire the account.
        assert not mega._account_locks["parallel-ranges"].locked()
        body = b"".join([chunk async for chunk in response.body_iterator])
        assert body == b"x" * 1024
        assert not mega._account_locks["parallel-ranges"].locked()

    asyncio.run(exercise())


def test_content_resumes_a_truncated_upstream_until_the_body_is_complete(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A dropped WebDAV connection must not shorten the response.

    The declared Content-Length is already on the wire, so the bridge re-issues
    a ranged request for the missing tail instead of letting h11 reject the
    response and break the connection.
    """
    full = b"a" * 1024 + b"b" * 1024
    requests: list[httpx.Request] = []

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del args, kwargs
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-webdav":
            return mega.CommandResult(
                0, "Serving http://127.0.0.1:43123/token/video.mp4\n", ""
            )
        return mega.CommandResult(0, "", "")

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(
                206,
                headers={
                    "Content-Length": "2048",
                    "Content-Range": "bytes 0-2047/2048",
                },
                stream=MockStream(full[:1024]),
            )
        assert request.headers["range"] == "bytes=1024-2047"
        return httpx.Response(
            206,
            headers={
                "Content-Length": "1024",
                "Content-Range": "bytes 1024-2047/2048",
            },
            stream=MockStream(full[1024:]),
        )

    async def unexpected_stop(home: Path) -> None:
        del home
        raise AssertionError("persistent account server must not be stopped")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "allocate_loopback_port", lambda: 43123)
    monkeypatch.setattr(
        mega,
        "create_content_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(mega, "stop_server", unexpected_stop)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    response = TestClient(mega.app).post(
        "/content",
        json={
            "account_key": "resume-account",
            "session": "mock-session",
            "path": "/video.mp4",
            "offset": 0,
            "length": 2048,
        },
    )

    assert response.status_code == 200
    assert response.content == full
    assert len(requests) == 2
    assert not mega._account_locks["resume-account"].locked()


@pytest.mark.parametrize("header", ["Content-Range", "Content-Length"])
def test_resume_rejects_wrong_bytes_before_forwarding(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, header: str
) -> None:
    calls = 0

    async def run(command: str, *args: str, **kwargs: object) -> mega.CommandResult:
        if command == "mega-whoami":
            return mega.CommandResult(0, "user@example.test", "")
        return mega.CommandResult(0, "http://127.0.0.1:43123/capability/file", "")

    async def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                206,
                headers={"Content-Length": "8", "Content-Range": "bytes 0-7/8"},
                stream=MockStream(b"abc"),
            )
        assert request.headers["range"] == "bytes=3-7"
        headers = {"Content-Length": "5", "Content-Range": "bytes 3-7/8"}
        headers[header] = "bytes 0-4/8" if header == "Content-Range" else "6"
        return httpx.Response(206, headers=headers, stream=MockStream(b"wrong"))

    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(mega, "run_command", run)
    monkeypatch.setattr(
        mega,
        "create_content_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    response = TestClient(mega.app).post(
        "/content",
        json={
            "account_key": "wrong-resume",
            "session": "synthetic",
            "path": "/file",
            "offset": 0,
            "length": 8,
        },
    )
    assert response.content == b"abc"
    assert calls == 2
    assert not mega._webdav_urls


def test_content_limits_resumes_of_a_repeatedly_truncated_upstream(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    requests: list[httpx.Request] = []

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del args, kwargs
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-webdav":
            return mega.CommandResult(
                0, "Serving http://127.0.0.1:43123/token/video.mp4\n", ""
            )
        return mega.CommandResult(0, "", "")

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        start = (len(requests) - 1) * 256
        return httpx.Response(
            206,
            headers={
                "Content-Length": str(2048 - start),
                "Content-Range": f"bytes {start}-2047/2048",
            },
            stream=MockStream(b"x" * 256),
        )

    async def unexpected_stop(home: Path) -> None:
        del home
        raise AssertionError("persistent account server must not be stopped")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "allocate_loopback_port", lambda: 43123)
    monkeypatch.setattr(
        mega,
        "create_content_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(mega, "stop_server", unexpected_stop)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    response = TestClient(mega.app).post(
        "/content",
        json={
            "account_key": "resume-capped",
            "session": "mock-session",
            "path": "/video.mp4",
            "offset": 0,
            "length": 2048,
        },
    )

    # The original request plus at most MAX_CONTENT_RESUMES resume attempts.
    assert response.status_code == 200
    assert len(requests) == 1 + mega.MAX_CONTENT_RESUMES
    assert response.content == b"x" * 256 * len(requests)
    assert not mega._account_locks["resume-capped"].locked()


@pytest.mark.parametrize("authenticated", (True, False))
def test_content_retries_failed_webdav_once_and_maps_auth_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, authenticated: bool
) -> None:
    """mega-webdav failures get one fresh-port retry.

    When the retry also fails the response must reflect the account's real
    state: 401 (which drives the API's reconnect flow) when the MEGAcmd session
    is gone, 502 only while the account is still authenticated.
    """
    ports = iter((43123, 43124))
    webdav_calls: list[tuple[str, ...]] = []
    identity_calls = 0

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del kwargs
        if command == "mega-webdav":
            webdav_calls.append(args)
            return mega.CommandResult(1, "", "serve failed for owner@example.test")
        return mega.CommandResult(0, "", "")

    async def fake_identity(home: Path, sensitive: object = ()) -> str | None:
        del home, sensitive
        nonlocal identity_calls
        identity_calls += 1
        if identity_calls == 1 or authenticated:
            return "account@example.test"
        return None

    def unexpected_client() -> httpx.AsyncClient:
        raise AssertionError("a failed WebDAV setup must not be requested")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "current_identity", fake_identity)
    monkeypatch.setattr(mega, "allocate_loopback_port", lambda: next(ports))
    monkeypatch.setattr(mega, "create_content_client", unexpected_client)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    account_key = f"webdav-failure-{authenticated}"
    response = TestClient(mega.app).post(
        "/content",
        json={
            "account_key": account_key,
            "session": "mock-session",
            "path": "/video.mp4",
        },
    )

    assert [args[-1] for args in webdav_calls] == ["--port=43123", "--port=43124"]
    if authenticated:
        assert response.status_code == 502
    else:
        assert response.status_code == 401
        assert response.json()["detail"] == "The MEGA connection must be reconnected"
    assert not mega._account_locks[account_key].locked()


def test_webdav_url_accepts_an_existing_loopback_port() -> None:
    url = "http://127.0.0.1:43124/token/video.mp4"
    assert mega.extract_webdav_url(f"Serving: {url}") == url


@pytest.mark.parametrize(
    "command_output",
    (
        "Serving: http://0.0.0.0:43123/token/video.mp4",
        "Serving: http://localhost:43123/token/video.mp4",
        "Serving: http://[::1]:43123/token/video.mp4",
        "Serving: https://127.0.0.1:43123/token/video.mp4",
        "Serving: http://127.0.0.1/token/video.mp4",
        "Serving: http://127.0.0.1:0/token/video.mp4",
        "Serving: http://127.0.0.1:43123/token/video.mp4 http://example.test/file",
    ),
)
def test_content_rejects_untrusted_webdav_url_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    command_output: str,
) -> None:
    commands: list[tuple[str, tuple[str, ...]]] = []
    stopped = False

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del kwargs
        commands.append((command, args))
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-webdav" and args[0] != "-d":
            return mega.CommandResult(0, command_output, "")
        return mega.CommandResult(0, "", "")

    async def fake_stop(home: Path) -> None:
        nonlocal stopped
        del home
        stopped = True

    def unexpected_client() -> httpx.AsyncClient:
        raise AssertionError("invalid WebDAV URL must not be requested")

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "allocate_loopback_port", lambda: 43123)
    monkeypatch.setattr(mega, "create_content_client", unexpected_client)
    monkeypatch.setattr(mega, "stop_server", fake_stop)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    response = TestClient(mega.app).post(
        "/content",
        json={
            "account_key": f"invalid-{command_output}",
            "session": "mock-session",
            "path": "/video.mp4",
        },
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "MEGA returned an invalid WebDAV endpoint"
    assert ("mega-webdav", ("-d", "/video.mp4")) not in commands
    assert not stopped
    assert not mega._account_locks[f"invalid-{command_output}"].locked()


def test_content_rejects_invalid_range_metadata_and_closes_upstream(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client: httpx.AsyncClient | None = None
    stopped = False

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del kwargs
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-webdav" and args[0] != "-d":
            return mega.CommandResult(0, "http://127.0.0.1:43123/token/file", "")
        return mega.CommandResult(0, "", "")

    async def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            206,
            headers={"Content-Length": "1023", "Content-Range": "bytes 0-1022/4096"},
            content=b"x" * 1023,
        )

    def fake_client() -> httpx.AsyncClient:
        nonlocal client
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return client

    async def fake_stop(home: Path) -> None:
        nonlocal stopped
        del home
        stopped = True

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "allocate_loopback_port", lambda: 43123)
    monkeypatch.setattr(mega, "create_content_client", fake_client)
    monkeypatch.setattr(mega, "stop_server", fake_stop)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)

    response = TestClient(mega.app).post(
        "/content",
        json={
            "account_key": "bad-range-metadata",
            "session": "mock-session",
            "path": "/video.mp4",
            "offset": 0,
            "length": 1024,
        },
    )

    assert response.status_code == 502
    assert client is not None and not client.is_closed
    assert not stopped
    assert not mega._account_locks["bad-range-metadata"].locked()


class FakeMediaReader:
    def __init__(self, content: bytes) -> None:
        self.content = content

    async def read(self, size: int) -> bytes:
        chunk = self.content[:size]
        self.content = self.content[size:]
        return chunk


class FakeMediaProcess:
    def __init__(
        self, stdout: bytes, stderr: bytes = b"", returncode: int | None = 0
    ) -> None:
        self.stdout = FakeMediaReader(stdout)
        self.stderr = FakeMediaReader(stderr)
        self.returncode = returncode
        self.terminated = False
        self.killed = False

    async def wait(self) -> int:
        while self.returncode is None:
            import asyncio

            await asyncio.sleep(0)
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


PROBE_DOCUMENT = b"""{
  "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "12.345", "bit_rate": "900000"},
  "streams": [
    {"index": 0, "codec_type": "video", "codec_name": "hevc", "width": 1920,
     "height": 1080, "avg_frame_rate": "30000/1001"},
    {"index": 1, "codec_type": "audio", "codec_name": "aac"},
    {"index": 2, "codec_type": "subtitle", "codec_name": "subrip",
     "tags": {"language": "eng", "title": "English CC"}},
    {"index": 3, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle",
     "tags": {"language": "jpn"}}
  ]
}"""


def install_media_fakes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    processes: list[FakeMediaProcess],
) -> tuple[list[tuple[str, tuple[str, ...]]], list[tuple[str, ...]]]:
    commands: list[tuple[str, tuple[str, ...]]] = []
    argv: list[tuple[str, ...]] = []

    async def fake_run(
        command: str, *args: str, **kwargs: object
    ) -> mega.CommandResult:
        del kwargs
        commands.append((command, args))
        if command == "mega-whoami":
            return mega.CommandResult(0, "Account e-mail: account@example.test\n", "")
        if command == "mega-webdav":
            return mega.CommandResult(
                0, "Serving http://127.0.0.1:43210/capability/file.mkv\n", ""
            )
        return mega.CommandResult(0, "", "")

    async def fake_exec(*args: str, **kwargs: object) -> FakeMediaProcess:
        del kwargs
        argv.append(args)
        if not processes:
            raise AssertionError("unexpected media subprocess")
        return processes.pop(0)

    monkeypatch.setattr(mega, "run_command", fake_run)
    monkeypatch.setattr(mega, "allocate_loopback_port", lambda: 43210)
    monkeypatch.setattr(mega.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(mega, "DATA_ROOT", tmp_path)
    return commands, argv


def test_probe_uses_private_webdav_ffprobe_and_normalizes_bounded_fields(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    commands, argv = install_media_fakes(
        monkeypatch, tmp_path, [FakeMediaProcess(PROBE_DOCUMENT)]
    )
    response = TestClient(mega.app).post(
        "/probe",
        json={"account_key": "probe-ok", "session": "secret", "path": "/file.mkv"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
        "duration_ms": 12345,
        "width": 1920,
        "height": 1080,
        "video_codec": "hevc",
        "audio_codec": "aac",
        "bit_rate": 900000,
        "frame_rate": 29.97003,
        "subtitle_tracks": [
            {
                "index": 2,
                "codec": "subrip",
                "language": "eng",
                "label": "English CC",
                "text_based": True,
            },
            {
                "index": 3,
                "codec": "hdmv_pgs_subtitle",
                "language": "jpn",
                "label": None,
                "text_based": False,
            },
        ],
    }
    assert ("mega-webdav", ("/file.mkv", "--port=43210")) in commands
    assert argv == [
        (
            str(mega.BIN_DIR / "ffprobe"),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "http://127.0.0.1:43210/capability/file.mkv",
        )
    ]
    assert "capability" not in response.text
    assert not mega._account_locks["probe-ok"].locked()


@pytest.mark.parametrize(
    "probe_output",
    (
        b"not-json",
        b"[]",
        b'{"format": [], "streams": []}',
        b'{"format": {}, "streams": [{"index": 0, "codec_type": "video", "codec_name": "h264", "avg_frame_rate": "1/0"}]}',
    ),
)
def test_probe_rejects_malformed_or_unbounded_documents(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, probe_output: bytes
) -> None:
    install_media_fakes(monkeypatch, tmp_path, [FakeMediaProcess(probe_output)])
    response = TestClient(mega.app).post(
        "/probe",
        json={
            "account_key": f"bad-probe-{probe_output!r}",
            "session": "s",
            "path": "/x",
        },
    )
    assert response.status_code == 502


def test_transcode_streams_fragmented_h264_aac_without_seek_or_range(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, argv = install_media_fakes(
        monkeypatch, tmp_path, [FakeMediaProcess(b"fragment-onefragment-two")]
    )
    client = TestClient(mega.app)
    payload = {"account_key": "transcode", "session": "s", "path": "/movie.mkv"}
    response = client.post("/transcode", json=payload)

    assert response.status_code == 200
    assert response.content == b"fragment-onefragment-two"
    assert response.headers["content-type"].startswith("video/mp4")
    assert response.headers["accept-ranges"] == "none"
    command = argv[0]
    assert command[0] == str(mega.BIN_DIR / "ffmpeg")
    assert command[command.index("-c:v") + 1] == "libx264"
    assert command[command.index("-c:a") + 1] == "aac"
    assert (
        command[command.index("-movflags") + 1]
        == "+frag_keyframe+empty_moov+default_base_moof"
    )
    assert "-ss" not in command and command[-2:] == ("mp4", "pipe:1")
    ranged = client.post("/transcode", json=payload, headers={"Range": "bytes=0-"})
    assert ranged.status_code == 416
    assert len(argv) == 1
    assert not mega._account_locks["transcode"].locked()


def test_subtitle_rejects_image_track_and_streams_selected_text_as_webvtt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, argv = install_media_fakes(
        monkeypatch,
        tmp_path,
        [
            FakeMediaProcess(PROBE_DOCUMENT),
            FakeMediaProcess(PROBE_DOCUMENT),
            FakeMediaProcess(b"WEBVTT\n\n00:00.000 --> 00:01.000\nHello\n"),
        ],
    )
    client = TestClient(mega.app)
    base = {"session": "s", "path": "/movie.mkv"}
    image = client.post(
        "/subtitle", json={**base, "account_key": "image-sub", "stream_index": 3}
    )
    text = client.post(
        "/subtitle", json={**base, "account_key": "text-sub", "stream_index": 2}
    )

    assert image.status_code == 415
    assert text.status_code == 200
    assert text.content.startswith(b"WEBVTT")
    assert text.headers["content-type"].startswith("text/vtt")
    ffmpeg = argv[-1]
    assert ffmpeg[ffmpeg.index("-map") + 1] == "0:2"
    assert ffmpeg[-3:] == ("-f", "webvtt", "pipe:1")
    assert not mega._account_locks["image-sub"].locked()
    assert not mega._account_locks["text-sub"].locked()


def test_media_cancel_endpoint_terminates_matching_operation() -> None:
    import hashlib

    operation_id = "11111111-1111-1111-1111-111111111111"
    process = FakeMediaProcess(b"", returncode=None)
    session = "synthetic-session"
    mega._media_processes[operation_id] = (
        process,
        "account",
        hashlib.sha256(session.encode()).hexdigest(),
    )
    response = TestClient(mega.app).post(
        "/media-cancel",
        json={
            "account_key": "account",
            "session": session,
            "operation_id": operation_id,
        },
    )
    assert response.status_code == 204
    assert process.terminated
    mega._media_processes.pop(operation_id, None)


def test_media_stream_cancellation_terminates_process_and_releases_lock() -> None:
    import asyncio

    async def exercise() -> None:
        process = FakeMediaProcess(b"first", returncode=None)
        lock = asyncio.Lock()
        await lock.acquire()
        stderr_task = asyncio.create_task(
            mega.read_bounded(process.stderr, 100, reject_overflow=False)
        )
        stream = mega.stream_media_stdout(
            process, stderr_task, lock, "secret-url", "session"
        )
        assert await anext(stream) == b"first"
        await stream.aclose()
        assert process.terminated
        assert not lock.locked()

    asyncio.run(exercise())
