import secrets
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.session import Session
from app.models.user import User
from app.providers.base import CloudProvider
from app.providers.factory import ProviderFactory
from app.providers.mega import MegaCmdProvider
from app.providers.mega_service import get_service_provider
from app.services.auth import digest_token

# Function scope closes the session (returning its pooled connection) as soon as
# the endpoint returns, before the response body is sent. With the default
# request scope, every stream, download and live conversion would hold a
# database connection for the whole transfer, and a handful of concurrent
# viewers would exhaust the pool and stall every other request. Response bodies
# must therefore never use the request's session; background work opens its own.
Db = Annotated[AsyncSession, Depends(get_db, scope="function")]
Config = Annotated[Settings, Depends(get_settings)]


def get_mega_provider(settings: Config) -> CloudProvider:
    if settings.mega_service_url:
        return get_service_provider(
            base_url=settings.mega_service_url,
            timeout_seconds=settings.mega_service_timeout_seconds,
        )
    return MegaCmdProvider(
        executable_directory=settings.megacmd_executable_directory,
        enabled=settings.megacmd_poc_enabled,
        command_timeout_seconds=settings.megacmd_command_timeout_seconds,
    )


MegaProvider = Annotated[CloudProvider, Depends(get_mega_provider)]


def get_provider_factory(mega: MegaProvider) -> ProviderFactory:
    return ProviderFactory({"mega": mega})


Providers = Annotated[ProviderFactory, Depends(get_provider_factory)]


async def get_current_session(
    request: Request,
    db: Db,
    settings: Config,
    session_token: Annotated[str | None, Cookie(alias="multi_session")] = None,
) -> Session:
    token = request.cookies.get(settings.session_cookie_name) or session_token
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )
    result = await db.execute(
        select(Session)
        .options(selectinload(Session.user))
        .where(
            Session.token_hash == digest_token(token),
            Session.revoked_at.is_(None),
            Session.expires_at > datetime.now(UTC),
        )
    )
    session = result.scalar_one_or_none()
    if session is None or session.user.status != "active":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )
    return session


CurrentSession = Annotated[Session, Depends(get_current_session)]


async def get_current_user(session: CurrentSession) -> User:
    return session.user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_csrf(
    request: Request,
    settings: Config,
    csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> None:
    csrf_cookie = request.cookies.get(settings.csrf_cookie_name)
    if not csrf_cookie or not csrf_header or not secrets.compare_digest(csrf_cookie, csrf_header):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF validation failed")
