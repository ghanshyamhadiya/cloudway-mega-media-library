"""The same HTTP and storage assertions run on SQLite and migrated PostgreSQL."""

import shutil
import uuid
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.models.cloud_account import CloudAccount, CloudCredential
from app.models.file_index import File, Folder
from app.models.media import PlaybackProgress
from app.providers.base import ConnectedIdentity, ProviderSessionError, ProviderUnavailableError
from app.services import cache_cleanup, media_filler, throughput
from app.services.media_cache import MediaCache
from tests.conftest import SessionFactory
from tests.test_files import setup_account
from tests.test_media_cache_routes import CachingProvider, eventually, video
from tests.test_media_cache_routes import cache as cache
from tests.test_media_cache_routes import provider as provider


async def test_locked_directory_is_retried_on_next_sweep(
    cache: MediaCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = await cache.open(uuid.uuid4(), "locked", 4)
    await cache.write(entry, 0, b"data")
    with monkeypatch.context() as patch:

        def locked(*args: object) -> None:
            raise PermissionError("open handle")

        patch.setattr(shutil, "rmtree", locked)
        await cache.delete(entry.file_id)
        assert entry.closed and entry.directory.exists()
        assert cache.total_bytes() == 4
        assert not await cache.ensure_space(cache.max_bytes, frozenset())
    await cache.sweep_idle()
    assert not entry.directory.exists()
    assert cache.total_bytes() == 0


async def test_cleanup_cannot_delete_replacement_entry(cache: MediaCache) -> None:
    old = await cache.open(uuid.uuid4(), "old", 4)
    replacement = await cache.open(old.file_id, "changed", 4)
    assert not await cache.delete(old.file_id, expected=old)
    assert cache.get(old.file_id) is replacement and not replacement.closed


async def account_url(client: AsyncClient) -> str:
    accounts = (await client.get("/api/v1/cloud-accounts")).json()
    return f"/api/v1/cloud-accounts/{accounts[0]['id']}"


async def test_disconnect_stops_filler_and_cascades_local_data(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    headers = {"X-CSRF-Token": csrf}
    url = await account_url(client)
    provider.first_chunk_delay = 60
    file_id = uuid.UUID(video_id)
    async with SessionFactory() as db:
        account = (await db.scalars(select(CloudAccount))).one()
        db.add(PlaybackProgress(file_id=file_id, user_id=account.user_id, duration_ms=5000))
        await db.commit()
        throughput.record(account.id, 5_000_000, 5)
    assert (
        await client.post(f"/api/v1/files/{video_id}/cache/pin", headers=headers)
    ).status_code == 200
    await eventually(lambda: bool(provider.stream_calls))
    entry = cache.get(file_id)
    assert entry and entry.pinned
    filler = media_filler.filler_for(file_id)
    assert filler and filler.active
    assert (await client.delete(url, headers=headers)).status_code == 204
    assert not filler.active and media_filler.filler_for(file_id) is None
    assert entry.closed and not entry.directory.exists() and cache.total_bytes() == 0
    assert throughput.get(account.id) is None
    assert (await client.delete(url, headers=headers)).status_code == 404
    async with SessionFactory() as db:
        for model in (CloudAccount, CloudCredential, Folder, File, PlaybackProgress):
            assert await db.scalar(select(func.count()).select_from(model)) == 0


async def test_failed_logout_preserves_account_and_pin_then_expired_session_can_disconnect(
    client: AsyncClient,
    provider: CachingProvider,
    cache: MediaCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf, video_id = await video(client)
    headers = {"X-CSRF-Token": csrf}
    url = await account_url(client)
    entry = await cache.open(uuid.UUID(video_id), "pin", 4)
    await cache.write(entry, 0, b"data")
    await cache.pin(entry.file_id, True)
    logout = AsyncMock(side_effect=[ProviderUnavailableError(), ProviderSessionError()])
    monkeypatch.setattr(provider, "disconnect", logout)
    assert (await client.delete(url, headers=headers)).status_code == 503
    assert await account_url(client) == url
    assert await cache.read(entry, 0, 4) == b"data"
    assert entry.pinned and not entry.closed
    assert (await client.delete(url, headers=headers)).status_code == 204
    assert not entry.directory.exists()


async def test_disconnect_spares_second_account(
    client: AsyncClient,
    provider: CachingProvider,
    cache: MediaCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf, video_id = await video(client)
    url = await account_url(client)
    headers = {"X-CSRF-Token": csrf}
    first = await cache.open(uuid.UUID(video_id), "first", 4)
    monkeypatch.setattr(
        provider,
        "import_current_session",
        AsyncMock(return_value=ConnectedIdentity("other@example.test", "mock-session")),
    )
    response = await client.post(
        "/api/v1/cloud-accounts/mega/connect", headers=headers, json={"display_name": "Second"}
    )
    second = uuid.UUID(response.json()["id"])
    assert (
        await client.post(f"/api/v1/cloud-accounts/{second}/sync", headers=headers)
    ).status_code == 200
    async with SessionFactory() as db:
        file_id = (
            await db.scalars(
                select(File.id).where(File.account_id == second, File.media_type == "video")
            )
        ).one()
    kept = await cache.open(file_id, "second", 4)
    await cache.write(kept, 0, b"keep")
    await cache.pin(file_id, True)
    assert (await client.delete(url, headers=headers)).status_code == 204
    assert not first.directory.exists()
    assert kept.pinned and await cache.read(kept, 0, 4) == b"keep"
    assert (await client.get("/api/v1/cache")).json()["total_bytes"] == 4


async def test_sync_only_discards_pins_after_successful_tombstone(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, video_id = await video(client)
    headers = {"X-CSRF-Token": csrf}
    url = await account_url(client) + "/sync"
    entry = await cache.open(uuid.UUID(video_id), "pin", 4)
    await cache.pin(entry.file_id, True)
    provider.tree["/Media"].clear()
    provider.fail_path = "/Media"
    assert (await client.post(url, headers=headers)).status_code == 503
    assert entry.directory.exists() and entry.pinned
    provider.fail_path = None
    assert (await client.post(url, headers=headers)).status_code == 200
    assert entry.closed and not entry.directory.exists()


async def test_restart_reclaims_orphans_but_preserves_live_pins_on_database_failure(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    _, video_id = await video(client)
    live, orphan = uuid.UUID(video_id), uuid.uuid4()
    for file_id in (live, orphan):
        entry = await cache.open(file_id, "pin", 4)
        await cache.write(entry, 0, b"data")
        await cache.pin(file_id, True)
    await cache.purge_on_startup()
    failed = AsyncMock()
    failed.scalars.side_effect = RuntimeError("database offline")
    with pytest.raises(RuntimeError, match="offline"):
        await cache_cleanup.prune_orphans(failed)
    assert cache.total_bytes() == 8
    async with SessionFactory() as db:
        await cache_cleanup.prune_orphans(db)
    assert not entry.directory.exists()
    assert cache.get(orphan) is None
    assert cache.get(live).pinned and cache.total_bytes() == 4


async def test_disconnect_refused_while_syncing(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, account_id = await setup_account(client)
    cache_cleanup.syncing.add(uuid.UUID(account_id))
    response = await client.delete(
        f"/api/v1/cloud-accounts/{account_id}", headers={"X-CSRF-Token": csrf}
    )
    assert response.status_code == 409
    assert await account_url(client) == f"/api/v1/cloud-accounts/{account_id}"


async def test_large_sync_can_be_disconnected(
    client: AsyncClient, provider: CachingProvider, cache: MediaCache
) -> None:
    csrf, account_id = await setup_account(client)
    headers = {"X-CSRF-Token": csrf}
    url = f"/api/v1/cloud-accounts/{account_id}"
    item = provider.tree["/Media"][0]
    provider.tree["/Media"] = [
        replace(item, provider_id=str(i), name=f"{i}.mp4", path=f"/Media/{i}.mp4")
        for i in range(1000)
    ]
    response = await client.post(f"{url}/sync", headers=headers)
    assert response.status_code == 200 and response.json()["files_seen"] == 1000
    assert (await client.delete(url, headers=headers)).status_code == 204
    async with SessionFactory() as db:
        assert await db.scalar(select(func.count()).select_from(File)) == 0
