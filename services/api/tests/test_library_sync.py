import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient

from app.api.v1 import library_sync
from app.models.library_sync import LibrarySync
from app.providers.factory import ProviderFactory
from tests.conftest import SessionFactory
from tests.test_files import ReadProvider, setup_account
from tests.test_files import read_provider as read_provider


@pytest.fixture(autouse=True)
def worker_dependencies(monkeypatch: pytest.MonkeyPatch, read_provider: ReadProvider) -> None:
    monkeypatch.setattr(library_sync, "AsyncSessionFactory", SessionFactory)
    monkeypatch.setattr(
        library_sync, "get_provider_factory", lambda _: ProviderFactory({"mega": read_provider})
    )


async def test_queue_deduplicates_and_worker_commits_index(client: AsyncClient) -> None:
    csrf, account = await setup_account(client)
    url = f"/api/v1/cloud-accounts/{account}/sync-jobs"
    headers = {"X-CSRF-Token": csrf}
    assert (await client.post(url)).status_code == 403
    first = await client.post(url, headers=headers)
    second = await client.post(url, headers=headers)
    assert first.status_code == second.status_code == 202
    assert first.json()["run_id"] == second.json()["run_id"]
    assert first.json()["status"] == "queued"
    claimed = await library_sync.claim()
    assert claimed is not None and claimed[0] == uuid.UUID(account)
    await library_sync.run_job(*claimed)
    jobs = (await client.get("/api/v1/cloud-accounts/sync-status")).json()
    assert jobs[0]["status"] == "succeeded"
    assert jobs[0]["files_seen"] == 2
    assert jobs[0]["folders_seen"] == 1


async def test_transient_failures_retry_then_scheduled_scan_becomes_due(
    client: AsyncClient, read_provider: ReadProvider
) -> None:
    csrf, account = await setup_account(client)
    url = f"/api/v1/cloud-accounts/{account}"
    headers = {"X-CSRF-Token": csrf}
    scheduled = await client.put(
        f"{url}/sync-schedule", headers=headers, json={"interval_minutes": 15}
    )
    assert scheduled.status_code == 200
    assert await library_sync.claim() is None
    async with SessionFactory() as db:
        job = await db.get(LibrarySync, uuid.UUID(account))
        assert job is not None
        job.next_sync_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()
    read_provider.fail_path = "/Media"
    claimed = await library_sync.claim()
    assert claimed is not None
    await library_sync.run_job(*claimed)
    jobs = (await client.get("/api/v1/cloud-accounts/sync-status")).json()
    assert jobs[0]["status"] == "retrying"
    assert jobs[0]["attempt"] == 1
    assert await library_sync.claim() is None
    async with SessionFactory() as db:
        job = await db.get(LibrarySync, uuid.UUID(account))
        assert job is not None
        job.run_after = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()
    read_provider.fail_path = None
    retry = await library_sync.claim()
    assert retry == claimed
    await library_sync.run_job(*retry)
    jobs = (await client.get("/api/v1/cloud-accounts/sync-status")).json()
    assert jobs[0]["status"] == "succeeded"
    assert jobs[0]["attempt"] == 2
    assert jobs[0]["next_sync_at"] is not None
    assert await library_sync.claim() is None
