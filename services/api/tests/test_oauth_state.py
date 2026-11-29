from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models.oauth_state import OAuthState
from app.models.user import User
from app.services.oauth_state import consume_oauth_state, create_oauth_state, state_digest
from tests.conftest import SessionFactory


async def test_oauth_state_is_hashed_expiring_and_single_use() -> None:
    async with SessionFactory() as db:
        user = User(
            email="oauth@example.test",
            password_hash="synthetic-hash",  # noqa: S106 - synthetic fixture
            display_name="OAuth User",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        raw, created = await create_oauth_state(
            db,
            user_id=user.id,
            provider="terabox",
            requested_alias="TeraBox Personal",
            redirect_uri="http://localhost/callback",
            ttl_seconds=600,
        )
        assert raw not in created.state_hash
        assert created.state_hash == state_digest(raw)
        assert await consume_oauth_state(db, provider="mega", raw_state=raw) is None
        consumed = await consume_oauth_state(db, provider="terabox", raw_state=raw)
        assert consumed is not None and consumed.consumed_at is not None
        assert await consume_oauth_state(db, provider="terabox", raw_state=raw) is None


async def test_expired_oauth_state_cannot_be_consumed() -> None:
    async with SessionFactory() as db:
        user = User(
            email="expired-oauth@example.test",
            password_hash="synthetic-hash",  # noqa: S106 - synthetic fixture
            display_name="OAuth User",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        raw, created = await create_oauth_state(
            db,
            user_id=user.id,
            provider="terabox",
            requested_alias="Expired",
            redirect_uri="http://localhost/callback",
            ttl_seconds=60,
        )
        created.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()
        assert await consume_oauth_state(db, provider="terabox", raw_state=raw) is None
        stored = await db.scalar(select(OAuthState).where(OAuthState.id == created.id))
        assert stored is not None and stored.consumed_at is None
