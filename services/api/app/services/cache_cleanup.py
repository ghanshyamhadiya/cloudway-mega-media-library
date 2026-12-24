"""Reconcile local media with the committed file index on this single API worker."""

import logging
import uuid
from itertools import batched

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.cloud_account import CloudAccount
from app.models.file_index import File
from app.services import media_filler
from app.services.media_cache import get_media_cache

logger = logging.getLogger("app.cache_cleanup")

# A disconnect must not race a traversal that can repopulate the index.
syncing: set[uuid.UUID] = set()
disconnecting: set[uuid.UUID] = set()


async def account_entries(
    db: AsyncSession, account_id: uuid.UUID, *, deleted_only: bool = False
) -> set[uuid.UUID]:
    """Bound query size by cached entries, even for a very large library."""
    if not get_settings().media_cache_enabled:
        return set()
    query = select(File.id).where(File.account_id == account_id)
    if deleted_only:
        query = query.where(File.deleted_at.is_not(None))
    found: set[uuid.UUID] = set()
    for batch in batched((entry.file_id for entry in get_media_cache().entries()), 500):
        found.update(await db.scalars(query.where(File.id.in_(batch))))
    return found


async def discard_files(file_ids: set[uuid.UUID]) -> None:
    """Run after commit. A cleanup failure must never turn a committed sync into a failure."""
    for file_id in file_ids:
        try:
            await media_filler.stop_filler(file_id)
            await get_media_cache().delete(file_id)
        except Exception:
            logger.exception("cache_discard_failed", extra={"file_id": str(file_id)})


async def prune_orphans(db: AsyncSession) -> None:
    """Recover from crashes between commit and disk cleanup, including old pins."""
    cache = get_media_cache()
    snapshot = {entry.file_id: entry for entry in cache.entries()}
    live: set[uuid.UUID] = set()
    for batch in batched(snapshot, 500):
        live.update(
            await db.scalars(
                select(File.id)
                .join(CloudAccount)
                .where(File.id.in_(batch), File.deleted_at.is_(None))
            )
        )
    # Never infer that an entry is orphaned from a failed or partial query.
    for file_id in snapshot.keys() - live:
        if cache.get(file_id) is snapshot[file_id]:
            await media_filler.stop_filler(file_id)
            await cache.delete(file_id, expected=snapshot[file_id])
