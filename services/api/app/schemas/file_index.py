import uuid
from datetime import datetime

from pydantic import BaseModel


class IndexedItemResponse(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    account_display_name: str
    provider: str
    kind: str
    name: str
    path_display: str
    parent_folder_id: uuid.UUID | None
    mime_type: str | None
    extension: str | None
    size_bytes: int | None
    media_type: str | None
    provider_modified_at: datetime | None
    favorite: bool = False
    progress_percent: int | None = None


class IndexedItemsResponse(BaseModel):
    items: list[IndexedItemResponse]
    total: int
    total_bytes: int = 0


class SyncResponse(BaseModel):
    folders_seen: int
    files_seen: int
    folders_tombstoned: int
    files_tombstoned: int
