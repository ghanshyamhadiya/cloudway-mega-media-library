import mimetypes
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.cloud_account import CloudAccount
from app.models.file_index import File, FileThumbnail, Folder
from app.providers.base import ReadContentProvider


@dataclass(frozen=True)
class SyncResult:
    folders_seen: int
    files_seen: int
    folders_tombstoned: int
    files_tombstoned: int


def classify(name: str, supplied_mime: str | None) -> tuple[str | None, str | None, str | None]:
    suffix = PurePosixPath(name).suffix.lower()
    extension = suffix[1:] if suffix else None
    mime = supplied_mime or mimetypes.guess_type(name)[0]
    media = mime.split("/", 1)[0] if mime and mime.startswith(("audio/", "video/")) else None
    return extension, mime, media


async def sync_account(
    db: AsyncSession,
    account: CloudAccount,
    provider: ReadContentProvider,
    session: str,
    *,
    max_items: int,
    max_folders: int,
    progress: Callable[[int, int], None] | None = None,
) -> SyncResult:
    scan_at = datetime.now(UTC)
    queue: deque[tuple[str, uuid.UUID | None]] = deque([("/", None)])
    folders_seen = files_seen = 0
    while queue:
        if folders_seen >= max_folders:
            raise RuntimeError("Folder sync safety limit exceeded")
        path, parent_id = queue.popleft()
        items = await provider.list_folder(session, str(account.id), path)
        if folders_seen + files_seen + len(items) > max_items:
            raise RuntimeError("Item sync safety limit exceeded")
        for item in items:
            if item.is_folder:
                result = await db.execute(
                    select(Folder).where(
                        Folder.account_id == account.id,
                        Folder.provider_folder_id == item.provider_id,
                    )
                )
                folder = result.scalar_one_or_none()
                if folder is None:
                    folder = Folder(
                        account_id=account.id,
                        provider_folder_id=item.provider_id,
                        parent_id=parent_id,
                        name=item.name,
                        path_display=item.path,
                        provider_modified_at=item.modified_at,
                        last_seen_at=scan_at,
                    )
                    db.add(folder)
                else:
                    folder.parent_id = parent_id
                    folder.name = item.name
                    folder.path_display = item.path
                    folder.provider_modified_at = item.modified_at
                    folder.last_seen_at = scan_at
                    folder.deleted_at = None
                await db.flush()
                queue.append((item.path, folder.id))
                folders_seen += 1
            else:
                file_result = await db.execute(
                    select(File).where(
                        File.account_id == account.id,
                        File.provider_file_id == item.provider_id,
                    )
                )
                file = file_result.scalar_one_or_none()
                extension, mime, media = classify(item.name, item.mime_type)
                values = {
                    "parent_folder_id": parent_id,
                    "name": item.name,
                    "path_display": item.path,
                    "mime_type": mime,
                    "extension": extension,
                    "size_bytes": item.size_bytes or 0,
                    "media_type": media,
                    "provider_modified_at": item.modified_at,
                    "last_seen_at": scan_at,
                    "deleted_at": None,
                }
                if file is None:
                    db.add(File(account_id=account.id, provider_file_id=item.provider_id, **values))
                else:
                    if (
                        file.size_bytes != values["size_bytes"]
                        or (
                            file.provider_modified_at.replace(tzinfo=UTC)
                            if file.provider_modified_at
                            else None
                        )
                        != item.modified_at
                        or file.path_display != item.path
                    ):
                        await db.execute(
                            delete(FileThumbnail).where(FileThumbnail.file_id == file.id)
                        )
                    for key, value in values.items():
                        setattr(file, key, value)
                files_seen += 1
            if progress is not None:
                progress(files_seen, folders_seen)
    stale_folders = (
        Folder.account_id == account.id,
        Folder.last_seen_at < scan_at,
        Folder.deleted_at.is_(None),
    )
    stale_files = (
        File.account_id == account.id,
        File.last_seen_at < scan_at,
        File.deleted_at.is_(None),
    )
    folders_tombstoned = await db.scalar(
        select(func.count()).select_from(Folder).where(*stale_folders)
    )
    files_tombstoned = await db.scalar(select(func.count()).select_from(File).where(*stale_files))
    await db.execute(update(Folder).where(*stale_folders).values(deleted_at=scan_at))
    await db.execute(update(File).where(*stale_files).values(deleted_at=scan_at))
    account.status = "connected"
    account.last_error_code = None
    account.last_error_message = None
    account.last_checked_at = scan_at
    return SyncResult(
        folders_seen,
        files_seen,
        folders_tombstoned or 0,
        files_tombstoned or 0,
    )
