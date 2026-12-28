"""Durable library sync queue for the single Cloudway API worker."""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select, update

from app.api.deps import CurrentUser, Db, get_mega_provider, get_provider_factory, require_csrf
from app.api.v1.files import owned_account, require_enabled, run_account_sync
from app.core.config import get_settings
from app.db.session import AsyncSessionFactory
from app.models.cloud_account import CloudAccount
from app.models.library_sync import LibrarySync
from app.providers.base import ProviderError
from app.schemas.file_index import SyncResponse
from app.services import cache_cleanup

router = APIRouter(prefix="/cloud-accounts", tags=["library sync"])
logger = logging.getLogger("app.library_sync")
ACTIVE = {"queued", "running", "retrying"}
RETRYABLE = {"PROVIDER_UNAVAILABLE", "PROVIDER_TIMEOUT", "RATE_LIMITED"}
MAX_ATTEMPTS = 3
POLL_SECONDS = 2
_queue_lock = asyncio.Lock()
_progress: dict[uuid.UUID, tuple[int, int]] = {}
Csrf = Annotated[None, Depends(require_csrf)]


class SyncStatus(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    account_id: uuid.UUID
    run_id: uuid.UUID | None = None
    status: str = "idle"
    attempt: int = 0
    files_seen: int = 0
    folders_seen: int = 0
    interval_minutes: int | None = None
    run_after: datetime | None = None
    next_sync_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None


class Schedule(BaseModel):
    interval_minutes: Annotated[int, Field(ge=15, le=10080)] | None


def queue(job: LibrarySync) -> None:
    job.run_id = uuid.uuid4()
    job.status = "queued"
    job.attempt = job.files_seen = job.folders_seen = 0
    job.run_after = datetime.now(UTC)
    job.finished_at = job.error = None


def finish(job: LibrarySync, status: str, *, error: str | None = None) -> None:
    now = datetime.now(UTC)
    job.status = status
    job.error = error
    job.finished_at = now
    job.run_after = None
    job.next_sync_at = (
        now + timedelta(minutes=job.interval_minutes) if job.interval_minutes else None
    )


@router.get("/sync-status", response_model=list[SyncStatus])
async def list_status(user: CurrentUser, db: Db) -> list[SyncStatus]:
    rows = await db.execute(
        select(CloudAccount.id, LibrarySync)
        .outerjoin(LibrarySync, LibrarySync.account_id == CloudAccount.id)
        .where(CloudAccount.user_id == user.id)
    )
    result = []
    for account_id, job in rows:
        state = SyncStatus.model_validate(job) if job else SyncStatus(account_id=account_id)
        counts = _progress.get(account_id) if state.status == "running" else None
        if counts is not None:
            state.files_seen, state.folders_seen = counts
        result.append(state)
    return result


@router.post("/{account_id}/sync-jobs", response_model=SyncStatus, status_code=202)
async def enqueue(account_id: uuid.UUID, user: CurrentUser, db: Db, _: Csrf) -> SyncStatus:
    async with _queue_lock:
        account = await owned_account(db, user.id, account_id)
        require_enabled(account)
        if account_id in cache_cleanup.disconnecting:
            raise HTTPException(409, "This account is being disconnected")
        job = await db.get(LibrarySync, account_id)
        if job is None:
            job = LibrarySync(account_id=account_id)
            db.add(job)
        if job.status not in ACTIVE:
            queue(job)
            await db.commit()
        return SyncStatus.model_validate(job)


@router.put("/{account_id}/sync-schedule", response_model=SyncStatus)
async def set_schedule(
    account_id: uuid.UUID, payload: Schedule, user: CurrentUser, db: Db, _: Csrf
) -> SyncStatus:
    async with _queue_lock:
        await owned_account(db, user.id, account_id)
        if account_id in cache_cleanup.disconnecting:
            raise HTTPException(409, "This account is being disconnected")
        job = await db.get(LibrarySync, account_id)
        if job is None:
            job = LibrarySync(account_id=account_id)
            db.add(job)
        if job.status in ACTIVE:
            raise HTTPException(409, "Change the schedule once the current sync finishes")
        job.interval_minutes = payload.interval_minutes
        job.next_sync_at = (
            datetime.now(UTC) + timedelta(minutes=payload.interval_minutes)
            if payload.interval_minutes
            else None
        )
        await db.commit()
        return SyncStatus.model_validate(job)


async def claim() -> tuple[uuid.UUID, uuid.UUID] | None:
    async with _queue_lock, AsyncSessionFactory() as db:
        now = datetime.now(UTC)
        busy = cache_cleanup.syncing | cache_cleanup.disconnecting
        rows = await db.execute(
            select(LibrarySync, CloudAccount.user_id)
            .join(CloudAccount, CloudAccount.id == LibrarySync.account_id)
            .where(
                LibrarySync.account_id.not_in(busy),
                or_(
                    and_(
                        LibrarySync.status.in_(("queued", "retrying")), LibrarySync.run_after <= now
                    ),
                    and_(
                        LibrarySync.status.not_in(ACTIVE),
                        LibrarySync.next_sync_at <= now,
                        CloudAccount.enabled.is_(True),
                        or_(
                            CloudAccount.last_error_code.is_(None),
                            CloudAccount.last_error_code.not_in(("REAUTH_REQUIRED", "AUTH_FAILED")),
                        ),
                    ),
                ),
            )
            .order_by(func.coalesce(LibrarySync.run_after, LibrarySync.next_sync_at))
            .limit(1)
        )
        row = rows.first()
        if row is None:
            return None
        job, user_id = row
        account_id = job.account_id
        if account_id in cache_cleanup.syncing or account_id in cache_cleanup.disconnecting:
            return None
        cache_cleanup.syncing.add(account_id)
        try:
            if job.status not in ACTIVE:
                queue(job)
            job.status = "running"
            job.attempt += 1
            job.files_seen = job.folders_seen = 0
            job.run_after = None
            job.error = None
            await db.commit()
        except BaseException:
            cache_cleanup.syncing.discard(account_id)
            raise
        return account_id, user_id


async def run_job(account_id: uuid.UUID, user_id: uuid.UUID) -> None:
    def progress(files: int, folders: int) -> None:
        _progress[account_id] = (files, folders)

    try:
        async with AsyncSessionFactory() as db:
            active_job = await db.get(LibrarySync, account_id)
            if active_job is None:
                return
            job: LibrarySync = active_job

            def complete(result: SyncResponse) -> None:
                job.files_seen = result.files_seen
                job.folders_seen = result.folders_seen
                finish(job, "succeeded")

            providers = get_provider_factory(get_mega_provider(get_settings()))
            await run_account_sync(
                account_id, user_id, db, providers, progress=progress, before_commit=complete
            )
    except Exception as exc:
        cause = exc.__cause__ if isinstance(exc, HTTPException) else exc
        retryable = isinstance(cause, ProviderError) and cause.code in RETRYABLE
        message = (
            cause.safe_message
            if isinstance(cause, ProviderError)
            else "Library sync failed. Check the account and try again."
        )
        async with AsyncSessionFactory() as db:
            current = await db.get(LibrarySync, account_id)
            if current is None or current.status != "running":
                return
            current.files_seen, current.folders_seen = _progress.get(account_id, (0, 0))
            if retryable and current.attempt < MAX_ATTEMPTS:
                current.status = "retrying"
                current.error = message
                current.run_after = datetime.now(UTC) + timedelta(seconds=30 * current.attempt)
            else:
                finish(current, "failed", error=message)
            await db.commit()
    finally:
        _progress.pop(account_id, None)
        cache_cleanup.syncing.discard(account_id)


async def worker() -> None:
    # No other API worker may run against this deployment. An interrupted scan
    # rolls back and is requeued with the interrupted attempt refunded.
    recover = True
    while True:
        try:
            if recover:
                async with AsyncSessionFactory() as db:
                    await db.execute(
                        update(LibrarySync)
                        .where(LibrarySync.status == "running")
                        .values(
                            status="queued",
                            attempt=LibrarySync.attempt - 1,
                            run_after=datetime.now(UTC),
                        )
                    )
                    await db.commit()
                recover = False
            item = await claim()
            if item is not None:
                await run_job(*item)
                continue
        except Exception:
            logger.exception("Library sync worker could not update its queue")
            recover = True
        await asyncio.sleep(POLL_SECONDS)
