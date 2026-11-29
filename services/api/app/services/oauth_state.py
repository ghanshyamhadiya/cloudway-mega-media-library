import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.oauth_state import OAuthState


def state_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def create_oauth_state(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    provider: str,
    requested_alias: str,
    redirect_uri: str,
    ttl_seconds: int,
    reconnect_account_id: uuid.UUID | None = None,
    encrypted_code_verifier: bytes | None = None,
) -> tuple[str, OAuthState]:
    raw = secrets.token_urlsafe(48)
    record = OAuthState(
        user_id=user_id,
        provider=provider,
        state_hash=state_digest(raw),
        requested_alias=requested_alias,
        redirect_uri=redirect_uri,
        reconnect_account_id=reconnect_account_id,
        encrypted_code_verifier=encrypted_code_verifier,
        expires_at=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    return raw, record


async def consume_oauth_state(
    db: AsyncSession, *, provider: str, raw_state: str
) -> OAuthState | None:
    result = await db.execute(
        select(OAuthState)
        .where(
            OAuthState.provider == provider,
            OAuthState.state_hash == state_digest(raw_state),
        )
        .with_for_update()
    )
    record = result.scalar_one_or_none()
    now = datetime.now(UTC)
    expires_at = record.expires_at if record is not None else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if record is None or record.consumed_at is not None or expires_at is None or expires_at <= now:
        return None
    record.consumed_at = now
    await db.commit()
    await db.refresh(record)
    return record
