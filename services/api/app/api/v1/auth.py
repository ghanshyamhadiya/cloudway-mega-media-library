from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.api.deps import Config, CurrentSession, CurrentUser, Db, require_csrf
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, UserResponse
from app.services import rate_limit
from app.services.auth import (
    DUMMY_HASH,
    create_session,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["authentication"])


def client_address(request: Request) -> str:
    # Behind a reverse proxy, run uvicorn with --proxy-headers and a trusted
    # --forwarded-allow-ips so this is the real client, not the proxy.
    return request.client.host if request.client else "unknown"


def refuse_if_limited(*checks: tuple[rate_limit.SlidingWindowLimiter, str]) -> None:
    waits = [limiter.retry_after(key) for limiter, key in checks]
    blocked = [wait for wait in waits if wait is not None]
    if blocked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts. Try again later.",
            headers={"Retry-After": str(int(max(blocked)) + 1)},
        )


def set_auth_cookies(response: Response, token: str, csrf_token: str, settings: Config) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.session_ttl_seconds,
        path="/",
    )
    response.set_cookie(
        settings.csrf_cookie_name,
        csrf_token,
        httponly=False,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.session_ttl_seconds,
        path="/",
    )


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest, request: Request, response: Response, db: Db, settings: Config
) -> User:
    if settings.registration_enabled is False or (
        settings.registration_enabled is None and settings.app_env == "production"
    ):
        raise HTTPException(403, "Registration is closed. Contact the workspace operator.")
    address = client_address(request)
    refuse_if_limited((rate_limit.registrations_by_ip, address))
    # Counted before hashing: Argon2 is deliberately expensive, so unthrottled
    # registrations are also a cheap way to burn the server's CPU.
    rate_limit.registrations_by_ip.hit(address)
    encoded = await run_in_threadpool(hash_password, payload.password)
    user = User(email=payload.email, password_hash=encoded, display_name=payload.display_name)
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Unable to register"
        ) from None
    token, csrf_token = await create_session(db, user, settings)
    set_auth_cookies(response, token, csrf_token, settings)
    return user


@router.post("/login", response_model=UserResponse)
async def login(
    payload: LoginRequest, request: Request, response: Response, db: Db, settings: Config
) -> User:
    email_key = str(payload.email).casefold()
    address = client_address(request)
    refuse_if_limited(
        (rate_limit.login_failures_by_email, email_key),
        (rate_limit.login_failures_by_ip, address),
    )
    result = await db.execute(select(User).where(User.email == payload.email))
    user = result.scalar_one_or_none()
    encoded = user.password_hash if user is not None else DUMMY_HASH
    valid = await run_in_threadpool(verify_password, payload.password, encoded)
    if not valid or user is None or user.status != "active":
        rate_limit.login_failures_by_email.hit(email_key)
        rate_limit.login_failures_by_ip.hit(address)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password"
        )
    rate_limit.login_failures_by_email.reset(email_key)
    token, csrf_token = await create_session(db, user, settings)
    set_auth_cookies(response, token, csrf_token, settings)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    session: CurrentSession,
    db: Db,
    settings: Config,
    _: Annotated[None, Depends(require_csrf)],
) -> None:
    session.revoked_at = datetime.now(UTC)
    await db.commit()
    response.delete_cookie(settings.session_cookie_name, path="/")
    response.delete_cookie(settings.csrf_cookie_name, path="/")


@router.get("/me", response_model=UserResponse)
async def me(user: CurrentUser) -> User:
    return user
