import asyncio
import hashlib
import logging
import re
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import PurePosixPath
from typing import Annotated, Literal, cast
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, selectinload

from app.api.deps import CurrentUser, Db, Providers, require_csrf
from app.core.config import get_settings
from app.db.session import AsyncSessionFactory
from app.models.cloud_account import CloudAccount, CloudCredential
from app.models.favorite import Favorite
from app.models.file_index import File, FileThumbnail, Folder
from app.models.media import FileMediaDiagnostic, FileSubtitleCache, PlaybackProgress
from app.models.user import User
from app.providers.base import (
    CloudProvider,
    MediaProvider,
    ProviderError,
    ProviderMediaInfo,
    ReadContentProvider,
    ThumbnailProvider,
    supports_media,
    supports_read_content,
    supports_thumbnails,
)
from app.providers.factory import ProviderFactory
from app.schemas.file_index import IndexedItemResponse, IndexedItemsResponse, SyncResponse
from app.schemas.media import (
    CachedFileSummary,
    CachePrefetchRequest,
    CacheStatusResponse,
    CacheSummaryResponse,
    MediaDiagnosticResponse,
    PlaybackNeighborsResponse,
    PlaybackProgressResponse,
    PlaybackProgressUpdate,
    PlaybackResponse,
    SubtitleTrackResponse,
)
from app.services import cache_cleanup, media_extents, media_filler, throughput
from app.services.credential_encryption import CredentialContext, CredentialEncryptionService
from app.services.file_sync import sync_account
from app.services.media_cache import CacheEntry, CacheError, get_media_cache

logger = logging.getLogger("app.files")
router = APIRouter(tags=["files"])
_RANGE = re.compile(r"bytes=(\d*)-(\d*)$")
_SIDECAR_EXTENSIONS = frozenset({"srt", "vtt", "ass", "ssa"})
_TEXT_SUBTITLE_CODECS = frozenset({"subrip", "ass", "ssa", "mov_text", "webvtt", "ttml"})
_transcode_global = asyncio.Semaphore(get_settings().transcode_max_global)
_transcode_users: defaultdict[uuid.UUID, asyncio.Semaphore] = defaultdict(
    lambda: asyncio.Semaphore(get_settings().transcode_max_per_user)
)
_transcode_accounts: defaultdict[uuid.UUID, asyncio.Semaphore] = defaultdict(
    lambda: asyncio.Semaphore(get_settings().transcode_max_per_account)
)
_transcode_heartbeats: dict[str, tuple[uuid.UUID, uuid.UUID, float]] = {}
_transcode_watchdogs: dict[str, asyncio.Task[None]] = {}

# Fast start: a confirmed container header answers /playback optimistically while
# the real ffprobe runs in the background. The task set keeps strong references
# so an unreferenced task cannot be collected mid-flight.
# Container detection checks the WebM magic or MP4 box type and major brand.
_HEADER_PROBE_BYTES = 12
_HEADER_SHARE_SECONDS = 1.0
_HEADER_PROBEABLE_EXTENSIONS = frozenset({"mp4", "m4v", "webm"})
_MP4_BRANDS = frozenset(
    {
        b"isom",
        b"iso2",
        b"iso4",
        b"iso5",
        b"iso6",
        b"mp41",
        b"mp42",
        b"avc1",
        b"dash",
        b"M4V ",
        b"mmp4",
    }
)
_WEBM_MAGIC = b"\x1a\x45\xdf\xa3"
_probe_tasks: set[asyncio.Task[None]] = set()
_probe_in_flight: set[uuid.UUID] = set()


def parse_range(value: str, size: int) -> tuple[int, int]:
    if "," in value:
        raise ValueError("Multiple ranges are not supported")
    match = _RANGE.fullmatch(value.strip())
    if not match or size <= 0:
        raise ValueError("Invalid range")
    first, last = match.groups()
    if not first and not last:
        raise ValueError("Invalid range")
    if not first:
        suffix = int(last)
        if suffix <= 0:
            raise ValueError("Invalid range")
        start = max(0, size - suffix)
        return start, size - start
    start = int(first)
    if start >= size:
        raise ValueError("Unsatisfiable range")
    end = size - 1 if not last else int(last)
    if end < start:
        raise ValueError("Invalid range")
    end = min(end, size - 1)
    return start, end - start + 1


def item_response(item: File | Folder, account: CloudAccount) -> IndexedItemResponse:
    common = {
        "id": item.id,
        "account_id": item.account_id,
        "account_display_name": account.display_name,
        "provider": account.provider,
        "name": item.name,
        "path_display": item.path_display,
        "provider_modified_at": item.provider_modified_at,
    }
    if isinstance(item, Folder):
        return IndexedItemResponse(
            **common,
            kind="folder",
            parent_folder_id=item.parent_id,
            mime_type=None,
            extension=None,
            size_bytes=None,
            media_type=None,
        )
    return IndexedItemResponse(
        **common,
        kind="file",
        parent_folder_id=item.parent_folder_id,
        mime_type=item.mime_type,
        extension=item.extension,
        size_bytes=item.size_bytes,
        media_type=item.media_type,
    )


async def owned_account(
    db: AsyncSession, user_id: uuid.UUID, account_id: uuid.UUID
) -> CloudAccount:
    result = await db.execute(
        select(CloudAccount)
        .options(selectinload(CloudAccount.credential))
        .where(CloudAccount.id == account_id, CloudAccount.user_id == user_id)
    )
    account = result.scalar_one_or_none()
    if account is None:
        raise HTTPException(404, "Cloud account not found")
    return account


async def owned_file(
    db: AsyncSession, user_id: uuid.UUID, file_id: uuid.UUID, *, for_stream: bool = False
) -> File:
    query = (
        select(File)
        .join(CloudAccount)
        .where(
            File.id == file_id,
            File.deleted_at.is_(None),
            CloudAccount.user_id == user_id,
        )
    )
    if for_stream:
        # Reuse the ownership join instead of two extra round trips per range.
        query = query.options(contains_eager(File.account).joinedload(CloudAccount.credential))
    result = await db.execute(query)
    file = result.scalar_one_or_none()
    if file is None:
        raise HTTPException(404, "File not found")
    return file


def require_enabled(account: CloudAccount) -> None:
    if not account.enabled:
        raise HTTPException(409, "Cloud account is disabled")


def credential(account: CloudAccount) -> CloudCredential:
    if account.credential is None:
        raise HTTPException(500, "Cloud credential is missing")
    return account.credential


def decrypt_session(account: CloudAccount) -> str:
    stored = credential(account)
    context = CredentialContext(account.id, account.provider, stored.credential_type)
    return CredentialEncryptionService(get_settings().app_secret_key).decrypt(
        stored.encrypted_payload, context
    )


def session_factory_for(account: CloudAccount) -> media_filler.SessionFactory:
    """Decrypts the session on demand for a long-running filler.

    The filler outlives the request, so it captures only the encrypted payload
    and decrypts per provider request rather than holding the plaintext session
    in memory for as long as a film takes to cache. No ORM object is retained.
    """
    stored = credential(account)
    context = CredentialContext(account.id, account.provider, stored.credential_type)
    payload = stored.encrypted_payload

    def decrypt() -> str:
        return CredentialEncryptionService(get_settings().app_secret_key).decrypt(payload, context)

    return decrypt


# A stopped bridge or a timeout says nothing about the account's own health, so
# these must not brand every one of its files as needing a reconnect.
_INFRASTRUCTURE_CODES = frozenset(
    {"PROVIDER_UNAVAILABLE", "PROVIDER_TIMEOUT", "TRANSCODE_UNAVAILABLE", "RATE_LIMITED"}
)


async def mark_account_failure(db: AsyncSession, account: CloudAccount, exc: ProviderError) -> None:
    """Record a provider failure against the account when it is the account's fault.

    The library reads this status to mark that account's files unavailable and to
    offer a reconnect, so one expired session never looks like a broken file. An
    outage of the shared MEGA service is a different problem: it affects every
    account equally, clears itself when the service returns, and a reconnect
    would do nothing about it.
    """
    if exc.code in _INFRASTRUCTURE_CODES or exc.code in {"NOT_FOUND", "UNSUPPORTED_MEDIA"}:
        return
    account.status = "reauth_required" if exc.code == "REAUTH_REQUIRED" else "degraded"
    account.last_error_code = exc.code
    account.last_error_message = exc.safe_message
    account.last_checked_at = datetime.now(UTC)
    await db.commit()


async def mark_account_healthy(db: AsyncSession, account: CloudAccount) -> None:
    if account.status == "connected" and account.last_error_code is None:
        return
    account.status = "connected"
    account.last_error_code = None
    account.last_error_message = None
    account.last_checked_at = datetime.now(UTC)
    await db.commit()


# Accounts with a sync in progress. Two concurrent full traversals of the same
# account double the provider load and race each other's tombstoning.
_syncs_running = cache_cleanup.syncing


@router.post("/cloud-accounts/{account_id}/sync", response_model=SyncResponse)
async def sync_cloud_account(
    account_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    providers: Providers,
    _: Annotated[None, Depends(require_csrf)],
) -> SyncResponse:
    if account_id in cache_cleanup.disconnecting:
        raise HTTPException(409, "This account is being disconnected")
    if account_id in _syncs_running:
        raise HTTPException(409, "A sync of this account is already running")
    _syncs_running.add(account_id)
    try:
        return await run_account_sync(account_id, user.id, db, providers)
    finally:
        _syncs_running.discard(account_id)


async def run_account_sync(
    account_id: uuid.UUID,
    user_id: uuid.UUID,
    db: AsyncSession,
    providers: ProviderFactory,
    *,
    progress: Callable[[int, int], None] | None = None,
    before_commit: Callable[[SyncResponse], None] | None = None,
) -> SyncResponse:
    account = await owned_account(db, user_id, account_id)
    require_enabled(account)
    provider = providers.get(account.provider)
    if not supports_read_content(provider):
        raise HTTPException(503, "Provider listing is unavailable")
    session = decrypt_session(account)
    settings = get_settings()
    try:
        result = await sync_account(
            db,
            account,
            cast(ReadContentProvider, provider),
            session,
            max_items=settings.mega_sync_max_items,
            max_folders=settings.mega_sync_max_folders,
            progress=progress,
        )
        removed = (
            await cache_cleanup.account_entries(db, account_id, deleted_only=True)
            if result.files_tombstoned
            else set()
        )
        response = SyncResponse(**result.__dict__)
        if before_commit is not None:
            before_commit(response)
        await db.commit()
    except Exception as exc:
        await db.rollback()
        account = await owned_account(db, user_id, account_id)
        code = exc.code if isinstance(exc, ProviderError) else "SYNC_FAILED"
        message = (
            exc.safe_message if isinstance(exc, ProviderError) else "The file index sync failed"
        )
        # A shared-service outage is not this account's fault; degrading it here
        # made every account look broken whenever the bridge was stopped.
        if code not in _INFRASTRUCTURE_CODES:
            account.status = "degraded"
            account.last_error_code = code
            account.last_error_message = message
        account.last_checked_at = datetime.now(UTC)
        await db.commit()
        raise HTTPException(503, message) from exc
    finally:
        session = ""

    await cache_cleanup.discard_files(removed)
    return response


async def list_items(
    db: AsyncSession,
    accounts: list[CloudAccount],
    user_id: uuid.UUID,
    *,
    folder_id: uuid.UUID | None,
    q: str | None,
    media_type: str | None,
    flat: bool = False,
    kind: Literal["all", "file", "folder"] = "all",
    limit: int,
    offset: int,
    sort: Literal["name", "newest"] = "name",
    search_accounts: bool = False,
    collection: Literal["all", "favorites", "in-progress"] = "all",
) -> IndexedItemsResponse:
    account_ids = [account.id for account in accounts]
    if not account_ids:
        return IndexedItemsResponse(items=[], total=0)
    folder_query = (
        select(Folder)
        .join(CloudAccount)
        .where(
            Folder.account_id.in_(account_ids),
            Folder.deleted_at.is_(None),
            CloudAccount.user_id == user_id,
        )
    )
    file_query = (
        select(File)
        .join(CloudAccount)
        .where(
            File.account_id.in_(account_ids),
            File.deleted_at.is_(None),
            CloudAccount.user_id == user_id,
        )
    )
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        account_match = CloudAccount.display_name.ilike(pattern, escape="\\")
        folder_match = Folder.name.ilike(pattern, escape="\\")
        file_match = File.name.ilike(pattern, escape="\\")
        folder_query = folder_query.where(
            or_(folder_match, account_match) if search_accounts else folder_match
        )
        file_query = file_query.where(
            or_(file_match, account_match) if search_accounts else file_match
        )
    if not flat and (not q or folder_id is not None):
        folder_query = folder_query.where(Folder.parent_id == folder_id)
        file_query = file_query.where(File.parent_folder_id == folder_id)
    if media_type:
        file_query = file_query.where(File.media_type == media_type)
    if collection == "favorites":
        file_query = file_query.where(
            select(Favorite.file_id)
            .where(Favorite.file_id == File.id, Favorite.user_id == user_id)
            .exists()
        )
    if collection == "in-progress":
        file_query = file_query.join(PlaybackProgress, PlaybackProgress.file_id == File.id).where(
            PlaybackProgress.user_id == user_id,
            PlaybackProgress.completed.is_(False),
            PlaybackProgress.position_ms > 0,
        )
    folder_count = (
        (await db.scalar(select(func.count()).select_from(folder_query.subquery())) or 0)
        if kind != "file" and media_type is None and collection == "all"
        else 0
    )
    file_count = (
        (await db.scalar(select(func.count()).select_from(file_query.subquery())) or 0)
        if kind != "folder"
        else 0
    )
    total_bytes = (
        (await db.scalar(select(func.sum(file_query.subquery().c.size_bytes))) or 0)
        if kind != "folder"
        else 0
    )
    folders: list[Folder] = []
    if offset < folder_count:
        folders = list(
            (
                await db.execute(
                    folder_query.order_by(func.lower(Folder.name), Folder.id)
                    .offset(offset)
                    .limit(limit)
                )
            ).scalars()
        )
    files: list[File] = []
    remaining = limit - len(folders)
    if remaining > 0 and file_count:
        if sort == "name":
            file_query = file_query.order_by(func.lower(File.name), File.id)
        elif collection == "in-progress":
            file_query = file_query.order_by(PlaybackProgress.updated_at.desc(), File.id)
        else:
            file_query = file_query.order_by(File.provider_modified_at.desc().nulls_last(), File.id)
        files = list(
            (
                await db.execute(file_query.offset(max(0, offset - folder_count)).limit(remaining))
            ).scalars()
        )
    account_map = {account.id: account for account in accounts}
    items = [item_response(folder, account_map[folder.account_id]) for folder in folders]
    favorite_ids: set[uuid.UUID] = set()
    progress_by_file: dict[uuid.UUID, int] = {}
    if files:
        file_ids = [file.id for file in files]
        favorite_ids = set(
            await db.scalars(
                select(Favorite.file_id).where(
                    Favorite.user_id == user_id, Favorite.file_id.in_(file_ids)
                )
            )
        )
        if collection == "in-progress":
            for progress in await db.scalars(
                select(PlaybackProgress).where(
                    PlaybackProgress.user_id == user_id, PlaybackProgress.file_id.in_(file_ids)
                )
            ):
                if progress.duration_ms > 0:
                    progress_by_file[progress.file_id] = min(
                        100, 100 * progress.position_ms // progress.duration_ms
                    )
    for file in files:
        item = item_response(file, account_map[file.account_id])
        item.favorite = file.id in favorite_ids
        item.progress_percent = progress_by_file.get(file.id)
        items.append(item)
    return IndexedItemsResponse(
        items=items,
        total=folder_count + file_count,
        total_bytes=total_bytes,
    )


def parse_account_ids(value: str) -> list[uuid.UUID]:
    parts = value.split(",")
    if not parts or len(parts) > 50 or any(not part or part != part.strip() for part in parts):
        raise HTTPException(422, "account_ids must contain 1 to 50 comma-separated UUIDs")
    try:
        parsed = [uuid.UUID(part) for part in parts]
    except ValueError as exc:
        raise HTTPException(422, "account_ids contains a malformed UUID") from exc
    if len(set(parsed)) != len(parsed):
        raise HTTPException(422, "account_ids must not contain duplicates")
    return parsed


async def owned_accounts(
    db: AsyncSession, user_id: uuid.UUID, requested_ids: list[uuid.UUID] | None
) -> list[CloudAccount]:
    query = select(CloudAccount).where(CloudAccount.user_id == user_id)
    if requested_ids is not None:
        query = query.where(CloudAccount.id.in_(requested_ids))
    accounts = list((await db.execute(query)).scalars())
    if requested_ids is not None and len(accounts) != len(requested_ids):
        raise HTTPException(404, "Cloud account not found")
    account_map = {account.id: account for account in accounts}
    return [account_map[account_id] for account_id in requested_ids] if requested_ids else accounts


@router.get("/files", response_model=IndexedItemsResponse)
async def files_list(
    user: CurrentUser,
    db: Db,
    account_id: uuid.UUID | None = None,
    account_ids: str | None = Query(default=None, max_length=1850),
    folder_id: uuid.UUID | None = None,
    q: str | None = Query(default=None, max_length=200),
    media_type: str | None = Query(default=None, pattern="^(audio|video)$"),
    flat: bool = False,
    kind: Literal["all", "file", "folder"] = "all",
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    sort: Literal["name", "newest"] = "name",
    search_accounts: bool = False,
    collection: Literal["all", "favorites", "in-progress"] = "all",
) -> IndexedItemsResponse:
    if account_id is not None and account_ids is not None:
        raise HTTPException(422, "account_id and account_ids cannot be combined")
    if flat and folder_id is not None:
        raise HTTPException(422, "flat and folder_id cannot be combined")
    if kind == "folder" and media_type is not None:
        raise HTTPException(422, "media_type cannot be used with kind=folder")
    requested_ids = [account_id] if account_id is not None else None
    if account_ids is not None:
        requested_ids = parse_account_ids(account_ids)
    accounts = await owned_accounts(db, user.id, requested_ids)
    if folder_id is not None:
        selected_ids = [account.id for account in accounts]
        folder = await db.execute(
            select(Folder)
            .join(CloudAccount)
            .where(
                Folder.id == folder_id,
                Folder.account_id.in_(selected_ids),
                Folder.deleted_at.is_(None),
                CloudAccount.user_id == user.id,
            )
        )
        selected_folder = folder.scalar_one_or_none()
        if selected_folder is None:
            raise HTTPException(404, "Folder not found")
        accounts = [account for account in accounts if account.id == selected_folder.account_id]
    return await list_items(
        db,
        accounts,
        user.id,
        folder_id=folder_id,
        q=q,
        media_type=media_type,
        flat=flat,
        kind=kind,
        limit=limit,
        offset=offset,
        sort=sort,
        search_accounts=search_accounts,
        collection=collection,
    )


@router.put("/files/{file_id}/favorite", status_code=204)
async def add_favorite(
    file_id: uuid.UUID, user: CurrentUser, db: Db, _: Annotated[None, Depends(require_csrf)]
) -> Response:
    user_id = user.id
    await owned_file(db, user_id, file_id)
    key = (user_id, file_id)
    if await db.get(Favorite, key) is None:
        db.add(Favorite(user_id=user_id, file_id=file_id))
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if await db.get(Favorite, key) is None:
                raise HTTPException(
                    409, "File changed. Refresh the library and try again."
                ) from exc
    return Response(status_code=204)


@router.delete("/files/{file_id}/favorite", status_code=204)
async def remove_favorite(
    file_id: uuid.UUID, user: CurrentUser, db: Db, _: Annotated[None, Depends(require_csrf)]
) -> Response:
    await owned_file(db, user.id, file_id)
    await db.execute(
        delete(Favorite).where(Favorite.user_id == user.id, Favorite.file_id == file_id)
    )
    await db.commit()
    return Response(status_code=204)


@router.get("/folders/{folder_id}/children", response_model=IndexedItemsResponse)
async def folder_children(
    folder_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> IndexedItemsResponse:
    result = await db.execute(
        select(Folder)
        .join(CloudAccount)
        .where(
            Folder.id == folder_id,
            Folder.deleted_at.is_(None),
            CloudAccount.user_id == user.id,
        )
    )
    folder = result.scalar_one_or_none()
    if folder is None:
        raise HTTPException(404, "Folder not found")
    account = await owned_account(db, user.id, folder.account_id)
    return await list_items(
        db,
        [account],
        user.id,
        folder_id=folder.id,
        q=None,
        media_type=None,
        limit=limit,
        offset=offset,
    )


@router.get("/files/{file_id}", response_model=IndexedItemResponse)
async def file_metadata(file_id: uuid.UUID, user: CurrentUser, db: Db) -> IndexedItemResponse:
    file = await owned_file(db, user.id, file_id)
    account = await owned_account(db, user.id, file.account_id)
    return item_response(file, account)


def media_fingerprint(file: File) -> str:
    modified = file.provider_modified_at.isoformat() if file.provider_modified_at else "unknown"
    return f"{file.provider_file_id}:{file.size_bytes}:{modified}:{file.path_display}"


def playback_mode(
    info: ProviderMediaInfo,
) -> tuple[Literal["native", "transcode", "unsupported"], bool]:
    if info.video_codec is None:
        return ("native", True) if info.audio_codec is not None else ("unsupported", False)
    container = (info.format_name or "").casefold()
    video = info.video_codec.casefold()
    audio = (info.audio_codec or "").casefold()
    mp4_container = any(value in container for value in ("mov", "mp4", "m4a", "3gp", "mj2"))
    webm_container = "webm" in container
    ogg_container = "ogg" in container
    if mp4_container and video in {"h264", "avc1", "mpeg4"} and audio in {"", "aac", "mp3"}:
        return "native", True
    if webm_container and video in {"vp8", "vp9", "av1"} and audio in {"", "opus", "vorbis"}:
        return "native", True
    if ogg_container and video in {"theora"} and audio in {"", "vorbis", "opus"}:
        return "native", True
    return "transcode", False


def diagnostic_response(value: FileMediaDiagnostic) -> MediaDiagnosticResponse:
    return MediaDiagnosticResponse(
        format_name=value.format_name,
        duration_ms=value.duration_ms,
        width=value.width,
        height=value.height,
        video_codec=value.video_codec,
        audio_codec=value.audio_codec,
        bit_rate=value.bit_rate,
        frame_rate=value.frame_rate,
    )


def progress_response(value: PlaybackProgress | None) -> PlaybackProgressResponse | None:
    if value is None or value.completed or value.position_ms < 10_000:
        return None
    if value.duration_ms and (
        value.position_ms >= value.duration_ms * 0.95
        or value.duration_ms - value.position_ms <= 30_000
    ):
        return None
    return PlaybackProgressResponse(
        position_ms=value.position_ms,
        duration_ms=value.duration_ms,
        completed=value.completed,
        updated_at=value.updated_at,
    )


def sidecar_track(video: File, candidate: File) -> SubtitleTrackResponse | None:
    extension = (candidate.extension or "").casefold()
    if extension not in _SIDECAR_EXTENSIONS or candidate.parent_folder_id != video.parent_folder_id:
        return None
    video_stem = PurePosixPath(video.name).stem.casefold()
    candidate_stem = PurePosixPath(candidate.name).stem
    folded_stem = candidate_stem.casefold()
    if folded_stem != video_stem and not folded_stem.startswith(f"{video_stem}."):
        return None
    language = None
    if folded_stem.startswith(f"{video_stem}."):
        language = candidate_stem[len(PurePosixPath(video.name).stem) + 1 :] or None
    return SubtitleTrackResponse(
        track_key=f"sidecar:{candidate.id}",
        source="sidecar",
        language=language,
        label=language or "Sidecar subtitles",
        codec=extension,
        text_based=True,
        available=True,
    )


async def subtitle_tracks(
    db: AsyncSession, file: File, diagnostic: FileMediaDiagnostic
) -> list[SubtitleTrackResponse]:
    tracks = [
        SubtitleTrackResponse(
            track_key=f"embedded:{int(str(track['index']))}",
            source="embedded",
            language=str(track["language"]) if track.get("language") else None,
            label=str(track.get("label") or track.get("language") or f"Track {track['index']}"),
            codec=str(track["codec"]),
            text_based=bool(track["text_based"]),
            available=bool(track["text_based"]),
        )
        for track in diagnostic.subtitle_tracks
        if isinstance(track, dict) and "index" in track and "codec" in track
    ]
    siblings = (
        await db.execute(
            select(File).where(
                File.account_id == file.account_id,
                File.parent_folder_id == file.parent_folder_id,
                File.id != file.id,
                File.deleted_at.is_(None),
                File.extension.in_(_SIDECAR_EXTENSIONS),
            )
        )
    ).scalars()
    tracks.extend(track for candidate in siblings if (track := sidecar_track(file, candidate)))
    return tracks


def header_confirms_container(extension: str | None, header: bytes) -> bool:
    ext = (extension or "").casefold()
    if ext == "webm":
        return header.startswith(_WEBM_MAGIC)
    if ext in {"mp4", "m4v"}:
        return len(header) >= 12 and header[4:8] == b"ftyp" and header[8:12] in _MP4_BRANDS
    return False


async def read_container_header(
    provider: ReadContentProvider, session: str, account_id: uuid.UUID, file: File
) -> bytes:
    """Reuse the opening range, with a bounded fallback for stalled fills."""
    length = min(file.size_bytes, _HEADER_PROBE_BYTES)
    if length <= 0:
        return b""
    if get_settings().media_cache_enabled:
        cache = get_media_cache()
        entry = cache.get(file.id)
        if entry is not None and entry.fingerprint == media_fingerprint(file):
            filler = media_filler.filler_for(file.id)
            try:
                if filler and filler.active and filler.target == 0:
                    async with asyncio.timeout(_HEADER_SHARE_SECONDS), entry.changed:
                        await entry.changed.wait_for(
                            lambda: entry.closed or media_extents.covers(entry.extents, 0, length)
                        )
                if not entry.closed and media_extents.covers(entry.extents, 0, length):
                    return await cache.read(entry, 0, length)
            except (TimeoutError, CacheError, OSError, ValueError):
                pass
    data = bytearray()
    async with provider.content_stream(
        session, str(account_id), file.path_display, 0, length
    ) as chunks:
        async for chunk in chunks:
            data.extend(chunk)
            if len(data) >= length:
                break
    return bytes(data)


async def store_diagnostic(
    db: AsyncSession,
    file: File,
    info: ProviderMediaInfo,
    fingerprint: str,
    cached: FileMediaDiagnostic | None,
) -> FileMediaDiagnostic:
    mode, seekable = playback_mode(info)
    values = {
        "fingerprint": fingerprint,
        "probed_at": datetime.now(UTC),
        "format_name": info.format_name,
        "duration_ms": info.duration_ms,
        "width": info.width,
        "height": info.height,
        "video_codec": info.video_codec,
        "audio_codec": info.audio_codec,
        "bit_rate": info.bit_rate,
        "frame_rate": info.frame_rate,
        "playback_mode": mode,
        "seekable": seekable,
        "subtitle_tracks": [track.__dict__ for track in info.subtitle_tracks],
    }
    if cached is None:
        cached = FileMediaDiagnostic(file_id=file.id, **values)
        db.add(cached)
    else:
        for key, value in values.items():
            setattr(cached, key, value)
    await db.commit()
    await db.refresh(cached)
    return cached


async def run_background_probe(
    file_id: uuid.UUID, account_id: uuid.UUID, provider: CloudProvider
) -> None:
    """Persists the real diagnostic after a provisional fast-start answer.

    Runs outside the request that scheduled it, so it opens its own session
    rather than borrowing one that closes with the response.
    """
    try:
        async with AsyncSessionFactory() as db:
            file = await db.get(File, file_id)
            result = await db.execute(
                select(CloudAccount)
                .options(selectinload(CloudAccount.credential))
                .where(CloudAccount.id == account_id)
            )
            account = result.scalar_one_or_none()
            if file is None or account is None or file.deleted_at is not None:
                return
            fingerprint = media_fingerprint(file)
            cached = await db.get(FileMediaDiagnostic, file.id)
            if cached is not None and cached.fingerprint == fingerprint:
                return
            session = decrypt_session(account)
            try:
                info = await cast(MediaProvider, provider).probe_media(
                    session, str(account.id), file.path_display
                )
            finally:
                session = ""
            await store_diagnostic(db, file, info, fingerprint, cached)
    except Exception as exc:
        logger.warning(
            "background_probe_failed",
            extra={
                "file_id": str(file_id),
                "provider_code": exc.code if isinstance(exc, ProviderError) else None,
            },
        )
    finally:
        _probe_in_flight.discard(file_id)


def schedule_background_probe(
    file_id: uuid.UUID, account_id: uuid.UUID, provider: CloudProvider
) -> None:
    if file_id in _probe_in_flight:
        return
    _probe_in_flight.add(file_id)
    task = asyncio.create_task(run_background_probe(file_id, account_id, provider))
    _probe_tasks.add(task)
    task.add_done_callback(_probe_tasks.discard)


async def ensure_diagnostic(
    db: AsyncSession,
    file: File,
    account: CloudAccount,
    provider: CloudProvider,
    *,
    allow_provisional: bool = False,
) -> FileMediaDiagnostic | None:
    """Returns the probed diagnostic, or None when a provisional answer was given.

    ``None`` is only possible with ``allow_provisional``: a file whose header
    confirms a natively playable container gets an optimistic descriptor while
    the real probe finishes in the background.
    """
    fingerprint = media_fingerprint(file)
    cached = await db.get(FileMediaDiagnostic, file.id)
    if cached is not None and cached.fingerprint == fingerprint:
        return cached
    if not supports_media(provider):
        raise HTTPException(503, "Media diagnostics are unavailable")
    session = decrypt_session(account)
    try:
        if (
            allow_provisional
            and supports_read_content(provider)
            and (file.extension or "").casefold() in _HEADER_PROBEABLE_EXTENSIONS
            and header_confirms_container(
                file.extension,
                await read_container_header(
                    cast(ReadContentProvider, provider),
                    session,
                    account.id,
                    file,
                ),
            )
        ):
            schedule_background_probe(file.id, account.id, provider)
            return None
        info = await cast(MediaProvider, provider).probe_media(
            session, str(account.id), file.path_display
        )
    except ProviderError as exc:
        await mark_account_failure(db, account, exc)
        raise
    finally:
        session = ""
    return await store_diagnostic(db, file, info, fingerprint, cached)


async def warm_cache_for_playback(
    db: AsyncSession, file: File, account: CloudAccount, provider: CloudProvider
) -> bool:
    """Starts the filler at byte 0 as soon as a player opens a native file.

    Every provider request pays a multi-second setup before its first byte.
    Without this, a cold start pays it twice in a row: once for the header read
    below, and again when the media element's first range request starts the
    filler. Starting the filler here overlaps the two, and the bytes it fetches
    are the ones the browser asks for first anyway.

    Only the first open warms: the player re-polls this route while a probe is
    pending, and re-targeting an existing filler to 0 would undo a seek.
    """
    if (
        not get_settings().media_cache_enabled
        or file.size_bytes <= 0
        or not supports_read_content(provider)
    ):
        return False
    # /cache/open can win the race with /playback and create an empty entry.
    # A viewer registration alone is not a running download.
    existing = get_media_cache().get(file.id)
    if existing is not None and (existing.extents or media_filler.filler_for(file.id)):
        return False
    diagnostic = await db.get(FileMediaDiagnostic, file.id)
    if diagnostic is not None and diagnostic.fingerprint == media_fingerprint(file):
        # Live conversion reads the source through the bridge, not the cache.
        if diagnostic.playback_mode != "native":
            return False
    elif (file.extension or "").casefold() not in _HEADER_PROBEABLE_EXTENSIONS:
        # Without a probe, only a container the header check can confirm is
        # likely to play natively; anything else may end up transcoded.
        return False
    entry = await get_media_cache().touch_or_create(
        file.id, media_fingerprint(file), file.size_bytes
    )
    attach_filler(entry, file, account, cast(ReadContentProvider, provider)).request(0)
    return True


async def abandon_warm_cache(file_id: uuid.UUID) -> None:
    """Undoes a warm start that will not be played natively, unless a viewer
    or "Keep offline" has claimed the entry in the meantime."""
    cache = get_media_cache()
    entry = cache.get(file_id)
    if entry is None or entry.refcount > 0 or entry.pinned:
        return
    await media_filler.stop_filler(file_id)
    await cache.delete(file_id)


@router.get("/files/{file_id}/playback", response_model=PlaybackResponse)
async def playback_descriptor(
    file_id: uuid.UUID, user: CurrentUser, db: Db, providers: Providers
) -> PlaybackResponse:
    file = await owned_file(db, user.id, file_id)
    if file.media_type not in {"audio", "video"}:
        raise HTTPException(415, "Only audio and video files can be played")
    account = await owned_account(db, user.id, file.account_id)
    require_enabled(account)
    provider = providers.get(account.provider)
    warmed = await warm_cache_for_playback(db, file, account, provider)
    try:
        diagnostic = await ensure_diagnostic(db, file, account, provider, allow_provisional=True)
    except BaseException:
        if warmed:
            await abandon_warm_cache(file.id)
        raise
    if warmed and diagnostic is not None and diagnostic.playback_mode != "native":
        await abandon_warm_cache(file.id)
    progress = await db.get(PlaybackProgress, (user.id, file.id))
    if diagnostic is None:
        # A confirmed container header is enough to start native playback; the
        # real probe is already running in the background.
        return PlaybackResponse(
            file_id=file.id,
            mode="native",
            seekable=True,
            provisional=True,
            diagnostic=MediaDiagnosticResponse(
                format_name=None,
                duration_ms=None,
                width=None,
                height=None,
                video_codec=None,
                audio_codec=None,
                bit_rate=None,
                frame_rate=None,
            ),
            subtitles=[],
            progress=progress_response(progress),
        )
    return PlaybackResponse(
        file_id=file.id,
        mode=cast(Literal["native", "transcode", "unsupported"], diagnostic.playback_mode),
        seekable=diagnostic.seekable,
        diagnostic=diagnostic_response(diagnostic),
        subtitles=await subtitle_tracks(db, file, diagnostic),
        progress=progress_response(progress) if diagnostic.seekable else None,
    )


@router.get("/files/{file_id}/neighbors", response_model=PlaybackNeighborsResponse)
async def playback_neighbors(
    file_id: uuid.UUID, user: CurrentUser, db: Db
) -> PlaybackNeighborsResponse:
    file = await owned_file(db, user.id, file_id)
    account = await owned_account(db, user.id, file.account_id)
    ordered = list(
        (
            await db.execute(
                select(File)
                .where(
                    File.account_id == file.account_id,
                    File.media_type == "video",
                    File.deleted_at.is_(None),
                )
                .order_by(func.lower(File.name), File.id)
            )
        ).scalars()
    )
    index = next((position for position, item in enumerate(ordered) if item.id == file.id), -1)
    previous = item_response(ordered[index - 1], account) if index > 0 else None
    next_item = (
        item_response(ordered[index + 1], account) if 0 <= index < len(ordered) - 1 else None
    )
    return PlaybackNeighborsResponse(previous=previous, next=next_item)


@router.get("/files/{file_id}/progress", response_model=PlaybackProgressResponse | None)
async def get_playback_progress(
    file_id: uuid.UUID, user: CurrentUser, db: Db
) -> PlaybackProgressResponse | None:
    file = await owned_file(db, user.id, file_id)
    return progress_response(await db.get(PlaybackProgress, (user.id, file.id)))


@router.put("/files/{file_id}/progress", status_code=204)
async def update_playback_progress(
    file_id: uuid.UUID,
    payload: PlaybackProgressUpdate,
    user: CurrentUser,
    db: Db,
    _: Annotated[None, Depends(require_csrf)],
) -> Response:
    file = await owned_file(db, user.id, file_id)
    current = await db.get(PlaybackProgress, (user.id, file.id))
    completed = payload.completed or (
        payload.duration_ms > 0
        and (
            payload.position_ms >= payload.duration_ms * 0.95
            or payload.duration_ms - payload.position_ms <= 30_000
        )
    )
    if payload.position_ms < 10_000 and not completed:
        if current is not None:
            await db.delete(current)
            await db.commit()
        return Response(status_code=204)
    if current is None:
        current = PlaybackProgress(
            user_id=user.id,
            file_id=file.id,
            position_ms=payload.position_ms,
            duration_ms=payload.duration_ms,
            completed=completed,
        )
        db.add(current)
    else:
        current.position_ms = payload.position_ms
        current.duration_ms = payload.duration_ms
        current.completed = completed
    await db.commit()
    return Response(status_code=204)


@router.get("/files/{file_id}/thumbnail")
async def file_thumbnail(
    file_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    db: Db,
    providers: Providers,
    size: Annotated[Literal["small", "large"], Query()] = "small",
) -> Response:
    """Serves the provider's own stored image for a file.

    Results are cached per file, including the absence of an image, so browsing a
    grid does not repeatedly ask the provider for files that have none.
    """
    file = await owned_file(db, user.id, file_id)
    cached = await db.get(FileThumbnail, (file.id, size))
    now = datetime.now(UTC)
    expires_after = (
        timedelta(minutes=5) if cached is not None and cached.data is None else timedelta(days=1)
    )
    expired = cached is not None and (now - cached.fetched_at.replace(tzinfo=UTC) >= expires_after)
    if cached is None or expired:
        account = await owned_account(db, user.id, file.account_id)
        require_enabled(account)
        provider = providers.get(account.provider)
        if not supports_thumbnails(provider):
            raise HTTPException(503, "Provider thumbnails are unavailable")
        session = decrypt_session(account)
        try:
            image = await cast(ThumbnailProvider, provider).fetch_image(
                session, str(account.id), file.path_display, prefer_preview=size == "large"
            )
        except ProviderError as exc:
            raise HTTPException(503, exc.safe_message) from exc
        finally:
            session = ""
        if cached is None:
            cached = FileThumbnail(file_id=file.id, variant=size)
            db.add(cached)
        cached.data = image.data if image else None
        cached.content_type = image.content_type if image else None
        cached.fetched_at = now
        await db.commit()
        await db.refresh(cached)

    if cached.data is None or cached.content_type is None:
        raise HTTPException(404, "No thumbnail is available for this file")

    etag = f'"{hashlib.sha256(cached.data).hexdigest()}"'
    headers = {
        "Cache-Control": "private, max-age=300, must-revalidate",
        "Vary": "Cookie",
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=cached.data, media_type=cached.content_type, headers=headers)


def content_disposition(name: str) -> str:
    fallback = "".join(
        char if char.isascii() and (char.isalnum() or char in ".-_ ") else "_" for char in name
    )
    fallback = fallback.replace('"', "_").strip() or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


def stream_headers(file: File, *, download: bool = False) -> dict[str, str]:
    headers = {
        "Content-Type": file.mime_type or "application/octet-stream",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    if download:
        headers["Content-Disposition"] = content_disposition(file.name)
    return headers


async def provider_body(
    provider: ReadContentProvider,
    session: str,
    account_id: uuid.UUID,
    path: str,
    offset: int,
    length: int | None,
) -> AsyncIterator[bytes]:
    sent = 0
    started = time.monotonic()
    try:
        async with provider.content_stream(
            session, str(account_id), path, offset, length
        ) as chunks:
            async for chunk in chunks:
                sent += len(chunk)
                yield chunk
    except ProviderError as exc:
        # The response headers are already on the wire by the time the body is
        # produced, so raising here cannot become an error status: Starlette
        # reports "response already started" and logs a stack trace instead.
        # End the stream instead; Content-Length makes the truncation visible
        # to the client, which retries through the probe endpoint.
        logger.warning(
            "provider_stream_failed",
            extra={"provider_code": exc.code, "account_id": str(account_id)},
        )
    finally:
        throughput.record(account_id, sent, time.monotonic() - started)
        session = ""


@router.get("/files/{file_id}/download")
async def download_file(
    file_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    db: Db,
    providers: Providers,
) -> StreamingResponse:
    file = await owned_file(db, user.id, file_id)
    account = await owned_account(db, user.id, file.account_id)
    require_enabled(account)
    provider = providers.get(account.provider)
    if not supports_read_content(provider):
        raise HTTPException(503, "Provider download is unavailable")
    headers = stream_headers(file, download=True)
    headers["Accept-Ranges"] = "bytes"
    offset, length, response_status = 0, file.size_bytes, 200
    provider_length: int | None = None
    range_value = request.headers.get("range")
    if range_value:
        try:
            offset, length = parse_range(range_value, file.size_bytes)
            provider_length = length
        except (ValueError, OverflowError):
            return StreamingResponse(
                iter(()),
                status_code=416,
                headers={**headers, "Content-Range": f"bytes */{file.size_bytes}"},
            )
        response_status = 206
        headers["Content-Range"] = f"bytes {offset}-{offset + length - 1}/{file.size_bytes}"
    headers["Content-Length"] = str(length)
    # A file kept offline (or one just watched) is already on local disk; serving
    # it from there is ~50x faster and spends none of the account's MEGA quota.
    entry = fully_cached_entry(file, offset, offset + length)
    if entry is not None:
        CACHE_METRICS["download_hits"] += 1
        headers["X-Cloudway-Cache"] = "hit"
        return StreamingResponse(
            cache_body(entry, offset, offset + length),
            status_code=response_status,
            headers=headers,
            media_type=file.mime_type,
        )
    body = provider_body(
        cast(ReadContentProvider, provider),
        decrypt_session(account),
        account.id,
        file.path_display,
        offset,
        provider_length,
    )
    return StreamingResponse(
        body,
        status_code=response_status,
        headers=headers,
        media_type=file.mime_type,
    )


@router.get("/files/{file_id}/subtitles", response_model=list[SubtitleTrackResponse])
async def list_subtitles(
    file_id: uuid.UUID, user: CurrentUser, db: Db, providers: Providers
) -> list[SubtitleTrackResponse]:
    file = await owned_file(db, user.id, file_id)
    account = await owned_account(db, user.id, file.account_id)
    require_enabled(account)
    diagnostic = await ensure_diagnostic(db, file, account, providers.get(account.provider))
    if diagnostic is None:
        raise HTTPException(503, "Media diagnostics are unavailable")
    return await subtitle_tracks(db, file, diagnostic)


@router.get("/files/{file_id}/subtitles/{track_key}")
async def subtitle_content(
    file_id: uuid.UUID,
    track_key: str,
    user: CurrentUser,
    db: Db,
    providers: Providers,
) -> Response:
    file = await owned_file(db, user.id, file_id)
    account = await owned_account(db, user.id, file.account_id)
    require_enabled(account)
    provider = providers.get(account.provider)
    if not supports_media(provider):
        raise HTTPException(503, "Subtitle extraction is unavailable")
    diagnostic = await ensure_diagnostic(db, file, account, provider)
    if diagnostic is None:
        raise HTTPException(503, "Media diagnostics are unavailable")
    tracks = {track.track_key: track for track in await subtitle_tracks(db, file, diagnostic)}
    track = tracks.get(track_key)
    if track is None:
        raise HTTPException(404, "Subtitle track not found")
    if not track.available or not track.text_based:
        raise HTTPException(415, "Image subtitle tracks are not supported")

    source_file = file
    stream_index: int | None = None
    if track.source == "embedded":
        try:
            stream_index = int(track_key.split(":", 1)[1])
        except (IndexError, ValueError) as exc:
            raise HTTPException(404, "Subtitle track not found") from exc
    else:
        try:
            sidecar_id = uuid.UUID(track_key.split(":", 1)[1])
        except (IndexError, ValueError) as exc:
            raise HTTPException(404, "Subtitle track not found") from exc
        source_file = await owned_file(db, user.id, sidecar_id)
        if (
            source_file.account_id != file.account_id
            or source_file.parent_folder_id != file.parent_folder_id
        ):
            raise HTTPException(404, "Subtitle track not found")

    source_fingerprint = media_fingerprint(source_file)
    cached = await db.get(FileSubtitleCache, (file.id, track_key))
    if cached is None or cached.source_fingerprint != source_fingerprint:
        session = decrypt_session(account)
        try:
            subtitle = await cast(MediaProvider, provider).extract_subtitle(
                session,
                str(account.id),
                source_file.path_display,
                stream_index=stream_index,
            )
        except ProviderError as exc:
            raise HTTPException(503, exc.safe_message) from exc
        finally:
            session = ""
        if cached is None:
            cached = FileSubtitleCache(
                file_id=file.id,
                track_key=track_key,
                source=track.source,
                language=track.language,
                label=track.label,
                vtt_data=subtitle.data,
                source_fingerprint=source_fingerprint,
            )
            db.add(cached)
        else:
            cached.source = track.source
            cached.language = track.language
            cached.label = track.label
            cached.vtt_data = subtitle.data
            cached.source_fingerprint = source_fingerprint
            cached.fetched_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(cached)
    return Response(
        content=cached.vtt_data,
        media_type="text/vtt; charset=utf-8",
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


async def transcode_watchdog(
    provider: MediaProvider,
    session: str,
    account_id: uuid.UUID,
    operation_id: str,
) -> None:
    try:
        while True:
            await asyncio.sleep(5)
            active = _transcode_heartbeats.get(operation_id)
            if active is None:
                return
            if time.monotonic() - active[2] <= get_settings().transcode_idle_timeout_seconds:
                continue
            _transcode_heartbeats.pop(operation_id, None)
            await provider.cancel_transcode(session, str(account_id), operation_id)
            return
    except (ProviderError, asyncio.CancelledError):
        return
    finally:
        session = ""
        _transcode_watchdogs.pop(operation_id, None)


async def acquire_transcode_slots(
    user_id: uuid.UUID, account_id: uuid.UUID
) -> tuple[asyncio.Semaphore, ...]:
    semaphores = (
        _transcode_global,
        _transcode_users[user_id],
        _transcode_accounts[account_id],
    )
    acquired: list[asyncio.Semaphore] = []
    try:
        for semaphore in semaphores:
            await asyncio.wait_for(semaphore.acquire(), timeout=0.05)
            acquired.append(semaphore)
    except TimeoutError as exc:
        for semaphore in reversed(acquired):
            semaphore.release()
        raise HTTPException(429, "Live conversion capacity is currently full") from exc
    return semaphores


async def provider_transcode_body(
    provider: MediaProvider,
    session: str,
    account_id: uuid.UUID,
    path: str,
    semaphores: tuple[asyncio.Semaphore, ...],
    operation_id: str,
) -> AsyncIterator[bytes]:
    try:
        async with provider.transcode_stream(
            session, str(account_id), path, operation_id
        ) as chunks:
            async for chunk in chunks:
                active = _transcode_heartbeats.get(operation_id)
                if active is None or (
                    time.monotonic() - active[2] > get_settings().transcode_idle_timeout_seconds
                ):
                    break
                yield chunk
    finally:
        session = ""
        _transcode_heartbeats.pop(operation_id, None)
        watchdog = _transcode_watchdogs.pop(operation_id, None)
        if watchdog is not None:
            watchdog.cancel()
        for semaphore in reversed(semaphores):
            semaphore.release()


@router.post("/files/{file_id}/transcode/{operation_id}/heartbeat", status_code=204)
async def transcode_heartbeat(
    file_id: uuid.UUID,
    operation_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    _: Annotated[None, Depends(require_csrf)],
) -> Response:
    file = await owned_file(db, user.id, file_id)
    operation_key = str(operation_id)
    active = _transcode_heartbeats.get(operation_key)
    if active is None or active[0] != user.id or active[1] != file.account_id:
        raise HTTPException(404, "Live conversion operation not found")
    _transcode_heartbeats[operation_key] = (active[0], active[1], time.monotonic())
    return Response(status_code=204)


@router.post("/files/{file_id}/transcode/{operation_id}/stop", status_code=204)
async def stop_transcode(
    file_id: uuid.UUID,
    operation_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    providers: Providers,
    _: Annotated[None, Depends(require_csrf)],
) -> Response:
    file = await owned_file(db, user.id, file_id)
    operation_key = str(operation_id)
    active = _transcode_heartbeats.get(operation_key)
    if active is not None and (active[0] != user.id or active[1] != file.account_id):
        raise HTTPException(404, "Live conversion operation not found")
    _transcode_heartbeats.pop(operation_key, None)
    watchdog = _transcode_watchdogs.pop(operation_key, None)
    if watchdog is not None:
        watchdog.cancel()
    account = await owned_account(db, user.id, file.account_id)
    provider = providers.get(account.provider)
    if supports_media(provider):
        session = decrypt_session(account)
        try:
            await cast(MediaProvider, provider).cancel_transcode(
                session, str(account.id), operation_key
            )
        except ProviderError:
            pass
        finally:
            session = ""
    return Response(status_code=204)


@router.get("/files/{file_id}/transcode")
async def transcode_file(
    file_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    db: Db,
    providers: Providers,
    operation_id: Annotated[uuid.UUID, Query()],
) -> StreamingResponse:
    if request.headers.get("range") is not None:
        raise HTTPException(416, "Range is not supported for live conversion")
    file = await owned_file(db, user.id, file_id)
    if file.media_type != "video":
        raise HTTPException(415, "Only video files can be converted")
    account = await owned_account(db, user.id, file.account_id)
    require_enabled(account)
    provider = providers.get(account.provider)
    if not supports_media(provider):
        raise HTTPException(503, "Live conversion is unavailable")
    diagnostic = await ensure_diagnostic(db, file, account, provider)
    if diagnostic is None:
        raise HTTPException(503, "Media diagnostics are unavailable")
    if diagnostic.playback_mode == "unsupported":
        raise HTTPException(415, "This media format cannot be converted")
    operation_key = str(operation_id)
    if operation_key in _transcode_heartbeats:
        raise HTTPException(409, "Live conversion operation already exists")
    semaphores = await acquire_transcode_slots(user.id, account.id)
    _transcode_heartbeats[operation_key] = (user.id, account.id, time.monotonic())
    media_provider = cast(MediaProvider, provider)
    session = decrypt_session(account)
    _transcode_watchdogs[operation_key] = asyncio.create_task(
        transcode_watchdog(media_provider, session, account.id, operation_key)
    )
    body = provider_transcode_body(
        media_provider,
        session,
        account.id,
        file.path_display,
        semaphores,
        operation_key,
    )
    return StreamingResponse(
        body,
        media_type="video/mp4",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/files/{file_id}/stream/probe", status_code=204)
async def probe_stream(
    file_id: uuid.UUID, user: CurrentUser, db: Db, providers: Providers
) -> Response:
    """Classify a playback failure by reading one byte through the provider.

    A media element only reports "something went wrong", so the player calls this
    after an error to learn whether the account needs reconnecting, the provider
    is throttling, or the network simply dropped and a retry is worth trying.
    """
    file = await owned_file(db, user.id, file_id)
    if file.media_type not in {"audio", "video"}:
        raise HTTPException(415, "Only audio and video files can be streamed")
    account = await owned_account(db, user.id, file.account_id)
    require_enabled(account)
    provider = providers.get(account.provider)
    if not supports_read_content(provider):
        raise HTTPException(503, "Provider streaming is unavailable")
    session = decrypt_session(account)
    try:
        async with cast(ReadContentProvider, provider).content_stream(
            session, str(account.id), file.path_display, 0, 1
        ) as chunks:
            async for _chunk in chunks:
                break
    except ProviderError as exc:
        await mark_account_failure(db, account, exc)
        raise
    finally:
        session = ""
    await mark_account_healthy(db, account)
    return Response(status_code=204)


@router.api_route("/files/{file_id}/stream", methods=["GET", "HEAD"])
async def stream_file(
    file_id: uuid.UUID, request: Request, user: CurrentUser, db: Db, providers: Providers
) -> Response:
    file = await owned_file(db, user.id, file_id, for_stream=request.method != "HEAD")
    if file.media_type not in {"audio", "video"}:
        raise HTTPException(415, "Only audio and video files can be streamed")
    headers = stream_headers(file)
    headers["Accept-Ranges"] = "bytes"
    offset, length, response_status = 0, file.size_bytes, 200
    provider_length: int | None = None
    range_value = request.headers.get("range")
    if range_value:
        try:
            offset, length = parse_range(range_value, file.size_bytes)
            provider_length = length
        except (ValueError, OverflowError):
            return Response(
                status_code=416,
                headers={**headers, "Content-Range": f"bytes */{file.size_bytes}"},
            )
        response_status = 206
        headers["Content-Range"] = f"bytes {offset}-{offset + length - 1}/{file.size_bytes}"
    headers["Content-Length"] = str(length)
    if request.method == "HEAD":
        return Response(status_code=response_status, headers=headers)
    account = file.account
    require_enabled(account)
    provider = providers.get(account.provider)
    if not supports_read_content(provider):
        raise HTTPException(503, "Provider streaming is unavailable")
    # Media elements always send Range; a plain GET must return the whole file
    # with a 200, which the cache cannot promise, so it keeps the direct path.
    if range_value and get_settings().media_cache_enabled and file.size_bytes > 0:
        cached = await serve_from_cache(
            file, account, cast(ReadContentProvider, provider), offset, length
        )
        if cached is not None:
            return cached
    body = provider_body(
        cast(ReadContentProvider, provider),
        decrypt_session(account),
        account.id,
        file.path_display,
        offset,
        provider_length,
    )
    return StreamingResponse(
        body, status_code=response_status, headers=headers, media_type=file.mime_type
    )


# One cached response covers at most this much. The browser asks again for the
# rest, which keeps each response tied to bytes that are really on disk.
CACHE_SERVE_MAX_BYTES = 8 * 1024 * 1024
# How long a request waits for the filler to reach its offset before giving up
# on the cache and proxying directly. First bytes normally land within seconds.
CACHE_WAIT_SECONDS = 25.0
# A direct proxy opens a second provider connection on the same account. MEGA
# caps throughput per account, so that connection halves the filler's rate and
# its bytes are never cached. While the filler is visibly heading for the
# requested offset, waiting a little longer is cheaper than competing with it.
CACHE_MAX_WAIT_SECONDS = 60.0
CACHE_WAIT_POLL_SECONDS = 1.0
CACHE_READ_BYTES = 256 * 1024


def attach_filler(
    entry: CacheEntry, file: File, account: CloudAccount, provider: ReadContentProvider
) -> media_filler.Filler:
    if account.id in cache_cleanup.disconnecting or entry.closed:
        raise HTTPException(409, "Media is no longer available for caching")
    return media_filler.ensure_filler(
        get_media_cache(),
        entry,
        provider,
        account.id,
        file.path_display,
        session_factory_for(account),
    )


async def serve_from_cache(
    file: File,
    account: CloudAccount,
    provider: ReadContentProvider,
    offset: int,
    length: int,
) -> Response | None:
    """Answers a range request from disk, or None to fall back to the proxy.

    The response covers only the bytes contiguously cached from ``offset`` at
    this moment. That is permitted for a 206 and is what makes the declared
    Content-Length always fulfillable, unlike a live proxy whose upstream can
    fall short mid-body.
    """
    cache = get_media_cache()
    entry = await cache.touch_or_create(file.id, media_fingerprint(file), file.size_bytes)
    if account.id in cache_cleanup.disconnecting:
        raise HTTPException(409, "This account is being disconnected")
    if not media_extents.covers(entry.extents, offset, offset + 1):
        filler = attach_filler(entry, file, account, provider)
        filler.request(offset)
        if not await wait_for_cached_offset(entry, filler, offset):
            CACHE_METRICS["fallbacks"] += 1
            return None
    CACHE_METRICS["hits"] += 1
    serve_end = min(
        offset + length,
        media_extents.contiguous_end(entry.extents, offset),
        offset + CACHE_SERVE_MAX_BYTES,
    )
    headers = stream_headers(file)
    headers["Accept-Ranges"] = "bytes"
    headers["Content-Range"] = f"bytes {offset}-{serve_end - 1}/{file.size_bytes}"
    headers["Content-Length"] = str(serve_end - offset)
    headers["X-Cloudway-Cache"] = "hit"
    return StreamingResponse(
        cache_body(entry, offset, serve_end),
        status_code=206,
        headers=headers,
        media_type=file.mime_type,
    )


async def cache_body(entry: CacheEntry, start: int, end: int) -> AsyncIterator[bytes]:
    cache = get_media_cache()
    position = start
    while position < end:
        step = min(CACHE_READ_BYTES, end - position)
        try:
            data = await cache.read(entry, position, position + step)
        except (CacheError, ValueError):
            # Only possible if the entry was deleted mid-response. The headers
            # are already sent, so end short; the client retries the range.
            logger.warning("media_cache_read_interrupted", extra={"file_id": str(entry.file_id)})
            return
        yield data
        position += step


def fully_cached_entry(file: File, start: int, end: int) -> CacheEntry | None:
    """The cache entry when it already holds every byte of ``[start, end)``."""
    if not get_settings().media_cache_enabled:
        return None
    entry = get_media_cache().get(file.id)
    if (
        entry is None
        or entry.closed
        or entry.fingerprint != media_fingerprint(file)
        or entry.size != file.size_bytes
        or not media_extents.covers(entry.extents, start, end)
    ):
        return None
    return entry


async def wait_for_cached_offset(
    entry: CacheEntry, filler: media_filler.Filler, offset: int
) -> bool:
    """Waits until ``offset`` is on disk; False means fall back to the proxy.

    Gives up at once when the filler cannot deliver (it failed, or the cache is
    full of pinned and in-use data), after ``CACHE_WAIT_SECONDS`` unless the
    filler is fetching right towards the offset, and in any case after
    ``CACHE_MAX_WAIT_SECONDS``.
    """

    def reachable() -> bool:
        return entry.closed or media_extents.contiguous_end(entry.extents, offset) > offset

    def heading_for_offset() -> bool:
        position = filler.position
        return (
            position is not None
            and position <= offset < position + media_filler.RETARGET_SLACK_BYTES
        )

    started = time.monotonic()
    while not reachable():
        if filler.failed or filler.stalled_on_space:
            return False
        elapsed = time.monotonic() - started
        if elapsed >= CACHE_MAX_WAIT_SECONDS or (
            elapsed >= CACHE_WAIT_SECONDS and not heading_for_offset()
        ):
            return False
        limit = CACHE_WAIT_SECONDS if elapsed < CACHE_WAIT_SECONDS else CACHE_MAX_WAIT_SECONDS
        try:
            async with entry.changed:
                await asyncio.wait_for(
                    entry.changed.wait_for(reachable),
                    min(CACHE_WAIT_POLL_SECONDS, limit - elapsed),
                )
        except TimeoutError:
            pass
    return not entry.closed


# Process-lifetime counters for the metrics endpoint.
CACHE_METRICS: dict[str, int] = {"hits": 0, "fallbacks": 0, "download_hits": 0}


def cache_status(file_id: uuid.UUID, size_bytes: int, account_id: uuid.UUID) -> CacheStatusResponse:
    entry = get_media_cache().get(file_id)
    filler = media_filler.filler_for(file_id)
    sample = throughput.get(account_id)
    return CacheStatusResponse(
        file_id=file_id,
        size_bytes=size_bytes,
        cached_bytes=entry.cached_bytes if entry else 0,
        disk_bytes=entry.disk_bytes if entry else 0,
        extents=list(entry.extents) if entry else [],
        pinned=entry.pinned if entry else False,
        filling=bool(filler and filler.active and entry is not None and filler.entry is entry),
        failed=bool(filler and filler.failed),
        stalled_on_space=bool(filler and filler.stalled_on_space),
        throughput_bytes_per_second=sample.bytes_per_second if sample else None,
    )


async def cacheable_file(db: AsyncSession, user_id: uuid.UUID, file_id: uuid.UUID) -> File:
    file = await owned_file(db, user_id, file_id)
    if file.account_id in cache_cleanup.disconnecting:
        raise HTTPException(409, "This account is being disconnected")
    if file.media_type not in {"audio", "video"}:
        raise HTTPException(415, "Only audio and video files can be cached")
    if not get_settings().media_cache_enabled:
        raise HTTPException(503, "The media cache is disabled")
    return file


@router.get("/files/{file_id}/cache", response_model=CacheStatusResponse)
async def get_file_cache(file_id: uuid.UUID, user: CurrentUser, db: Db) -> CacheStatusResponse:
    file = await owned_file(db, user.id, file_id)
    return cache_status(file.id, file.size_bytes, file.account_id)


@router.post("/files/{file_id}/cache/open", response_model=CacheStatusResponse)
async def open_file_cache(
    file_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    _: Annotated[None, Depends(require_csrf)],
) -> CacheStatusResponse:
    """Registers a viewer so the entry survives until the player closes."""
    file = await cacheable_file(db, user.id, file_id)
    await get_media_cache().open(file.id, media_fingerprint(file), file.size_bytes)
    return cache_status(file.id, file.size_bytes, file.account_id)


@router.post("/files/{file_id}/cache/release", status_code=204)
async def release_file_cache(
    file_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    _: Annotated[None, Depends(require_csrf)],
) -> Response:
    """Drops a viewer; the last one out deletes an unpinned entry."""
    file = await owned_file(db, user.id, file_id)
    cache = get_media_cache()
    await cache.release(file.id)
    if cache.get(file.id) is None:
        await media_filler.stop_filler(file.id)
    return Response(status_code=204)


@router.post("/files/{file_id}/cache/pin", response_model=CacheStatusResponse)
async def pin_file_cache(
    file_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    providers: Providers,
    _: Annotated[None, Depends(require_csrf)],
) -> CacheStatusResponse:
    """Keep offline: pins the entry and caches the whole file in the background."""
    file = await cacheable_file(db, user.id, file_id)
    account = await owned_account(db, user.id, file.account_id)
    require_enabled(account)
    provider = providers.get(account.provider)
    if not supports_read_content(provider):
        raise HTTPException(503, "Provider streaming is unavailable")
    cache = get_media_cache()
    entry = await cache.touch_or_create(file.id, media_fingerprint(file), file.size_bytes)
    await cache.pin(file.id, True)
    filler = attach_filler(entry, file, account, cast(ReadContentProvider, provider))
    gap = media_extents.first_gap(entry.extents, 0, entry.size)
    if gap is not None:
        filler.request(gap[0])
    return cache_status(file.id, file.size_bytes, file.account_id)


@router.post("/files/{file_id}/cache/prefetch", response_model=CacheStatusResponse)
async def prefetch_file_cache(
    file_id: uuid.UUID,
    payload: CachePrefetchRequest,
    user: CurrentUser,
    db: Db,
    providers: Providers,
    _: Annotated[None, Depends(require_csrf)],
) -> CacheStatusResponse:
    """Starts filling from where the viewer will play, before playback begins.

    While the player waits for a smooth start the media element is paused and
    requests nothing, so without this the filler would sit at byte 0 even when
    the viewer is resuming an hour in.
    """
    file = await cacheable_file(db, user.id, file_id)
    if payload.offset >= file.size_bytes:
        raise HTTPException(416, "Offset is beyond the end of the file")
    account = await owned_account(db, user.id, file.account_id)
    require_enabled(account)
    provider = providers.get(account.provider)
    if not supports_read_content(provider):
        raise HTTPException(503, "Provider streaming is unavailable")
    entry = await get_media_cache().touch_or_create(
        file.id, media_fingerprint(file), file.size_bytes
    )
    attach_filler(entry, file, account, cast(ReadContentProvider, provider)).prioritise(
        payload.offset
    )
    return cache_status(file.id, file.size_bytes, file.account_id)


@router.delete("/files/{file_id}/cache/pin", response_model=CacheStatusResponse)
async def unpin_file_cache(
    file_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    _: Annotated[None, Depends(require_csrf)],
) -> CacheStatusResponse:
    file = await owned_file(db, user.id, file_id)
    cache = get_media_cache()
    entry = await cache.pin(file.id, False)
    # Unpinned with no viewer left: it is now ordinary session data, so drop it.
    if entry is not None and entry.refcount == 0:
        await cache.delete(file.id)
        await media_filler.stop_filler(file.id)
    return cache_status(file.id, file.size_bytes, file.account_id)


@router.delete("/files/{file_id}/cache", status_code=204)
async def delete_file_cache(
    file_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    _: Annotated[None, Depends(require_csrf)],
) -> Response:
    file = await owned_file(db, user.id, file_id)
    await media_filler.stop_filler(file.id)
    await get_media_cache().delete(file.id)
    return Response(status_code=204)


async def owned_cached_files(db: AsyncSession, user_id: uuid.UUID) -> list[File]:
    """The caller's files that have a cache entry.

    The cache is process-wide, so listing must filter by ownership or it would
    reveal other users' file IDs and sizes.
    """
    cached_ids = [entry.file_id for entry in get_media_cache().entries()]
    if not cached_ids:
        return []
    files: list[File] = []
    for batch in batched(cached_ids, 500):
        files.extend(
            await db.scalars(
                select(File)
                .join(CloudAccount)
                .where(
                    File.id.in_(batch),
                    File.deleted_at.is_(None),
                    CloudAccount.user_id == user_id,
                )
            )
        )
    return files


@router.get("/cache", response_model=CacheSummaryResponse)
async def get_cache_summary(user: CurrentUser, db: Db) -> CacheSummaryResponse:
    files = await owned_cached_files(db, user.id)
    entries = [
        CachedFileSummary(
            name=file.name, **cache_status(file.id, file.size_bytes, file.account_id).model_dump()
        )
        for file in files
    ]
    return CacheSummaryResponse(
        total_bytes=sum(entry.disk_bytes for entry in entries),
        max_bytes=get_media_cache().max_bytes,
        entries=entries,
    )


@router.delete("/cache", status_code=204)
async def clear_cache(
    user: CurrentUser,
    db: Db,
    _: Annotated[None, Depends(require_csrf)],
    include_pinned: bool = False,
) -> Response:
    cache = get_media_cache()
    for file in await owned_cached_files(db, user.id):
        entry = cache.get(file.id)
        if entry is None or (entry.pinned and not include_pinned):
            continue
        await media_filler.stop_filler(file.id)
        await cache.delete(file.id)
    return Response(status_code=204)
