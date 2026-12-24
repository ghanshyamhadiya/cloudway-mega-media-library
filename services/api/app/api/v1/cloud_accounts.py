import uuid
from datetime import UTC, datetime
from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, Db, MegaProvider, Providers, require_csrf
from app.core.config import get_settings
from app.models.cloud_account import CloudAccount, CloudCredential
from app.providers.base import (
    CloudProvider,
    ConnectedIdentity,
    PasswordLoginProvider,
    ProviderError,
    ProviderSessionError,
    supports_password_login,
)
from app.schemas.cloud_account import (
    CloudAccountResponse,
    CloudAccountUpdateRequest,
    CloudCapabilitiesResponse,
    MegaConnectRequest,
)
from app.services import cache_cleanup, media_filler, throughput
from app.services.credential_encryption import CredentialContext, CredentialEncryptionService

router = APIRouter(prefix="/cloud-accounts", tags=["cloud accounts"])
_MEGA_CREDENTIAL_TYPE = "session"


def _mega_context(account_id: uuid.UUID) -> CredentialContext:
    return CredentialContext(account_id, "mega", _MEGA_CREDENTIAL_TYPE)


def _context(account: CloudAccount) -> CredentialContext:
    stored = _credential(account)
    return CredentialContext(account.id, account.provider, stored.credential_type)


def _response(account: CloudAccount, provider: CloudProvider) -> CloudAccountResponse:
    capabilities = provider.capabilities
    sample = throughput.get(account.id)
    return CloudAccountResponse.model_validate(
        {
            "id": account.id,
            "provider": account.provider,
            "display_name": account.display_name,
            "provider_account_id": account.provider_account_id,
            "status": account.status,
            "enabled": account.enabled,
            "last_checked_at": account.last_checked_at,
            "last_error_code": account.last_error_code,
            "last_error_message": account.last_error_message,
            "created_at": account.created_at,
            "updated_at": account.updated_at,
            "throughput_bytes_per_sec": sample.bytes_per_second if sample else None,
            "throughput_sampled_at": sample.sampled_at if sample else None,
            "capabilities": CloudCapabilitiesResponse(
                check_connection=capabilities.check_connection,
                disconnect=capabilities.disconnect,
                list_root=capabilities.list_root,
                download=capabilities.download,
                streaming=capabilities.streaming,
            ),
        }
    )


def _credential(account: CloudAccount) -> CloudCredential:
    if account.credential is None:
        raise HTTPException(status_code=500, detail="Cloud credential is missing")
    return account.credential


def _provider_http_error(exc: ProviderError) -> HTTPException:
    code = status.HTTP_503_SERVICE_UNAVAILABLE
    if exc.code in {"AUTH_FAILED", "REAUTH_REQUIRED"}:
        code = status.HTTP_401_UNAUTHORIZED
    return HTTPException(status_code=code, detail=exc.safe_message)


async def _authenticate(
    payload: MegaConnectRequest,
    provider: CloudProvider,
    connect_key: str,
    use_password_login: bool,
) -> ConnectedIdentity:
    if not use_password_login:
        return await provider.import_current_session(connect_key)
    assert payload.email is not None
    assert payload.password is not None
    login_provider = cast(PasswordLoginProvider, provider)
    # The plaintext password exists only for this call and is never persisted or logged.
    password = payload.password.get_secret_value()
    try:
        return await login_provider.connect_with_password(payload.email, password, connect_key)
    finally:
        password = ""
        del password


async def _owned_account(db: Db, user_id: uuid.UUID, account_id: uuid.UUID) -> CloudAccount:
    result = await db.execute(
        select(CloudAccount)
        .options(selectinload(CloudAccount.credential))
        .where(CloudAccount.id == account_id, CloudAccount.user_id == user_id)
    )
    account = result.scalar_one_or_none()
    if account is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cloud account not found")
    return account


async def _available_display_name(
    db: Db, user_id: uuid.UUID, requested: str, account_id: uuid.UUID | None
) -> str:
    """Returns the requested alias, or the next free "name (n)" variant.

    Aliases are unique per user, and every MEGA account is offered the same
    default name, so connecting a second one must not fail on the constraint.
    """
    taken = set(
        (
            await db.scalars(
                select(CloudAccount.display_name).where(
                    CloudAccount.user_id == user_id,
                    CloudAccount.id != account_id if account_id is not None else true(),
                )
            )
        ).all()
    )
    if requested not in taken:
        return requested
    # The column is bounded, so the suffix has to fit inside the same length.
    limit = CloudAccount.display_name.type.length or 120
    for index in range(2, len(taken) + 3):
        suffix = f" ({index})"
        candidate = f"{requested[: limit - len(suffix)].rstrip()}{suffix}"
        if candidate not in taken:
            return candidate
    raise HTTPException(status_code=409, detail="Alias already in use")


@router.get("", response_model=list[CloudAccountResponse])
async def list_accounts(
    user: CurrentUser, db: Db, providers: Providers
) -> list[CloudAccountResponse]:
    result = await db.execute(
        select(CloudAccount)
        .where(CloudAccount.user_id == user.id)
        .order_by(CloudAccount.created_at, CloudAccount.id)
    )
    return [_response(account, providers.get(account.provider)) for account in result.scalars()]


@router.post(
    "/mega/connect", response_model=CloudAccountResponse, status_code=status.HTTP_201_CREATED
)
async def connect_mega(
    payload: MegaConnectRequest,
    user: CurrentUser,
    db: Db,
    provider: MegaProvider,
    _: Annotated[None, Depends(require_csrf)],
) -> CloudAccountResponse:
    use_password_login = (
        payload.email is not None
        and payload.password is not None
        and supports_password_login(provider)
    )
    account: CloudAccount | None = None
    if payload.email is not None:
        existing_result = await db.execute(
            select(CloudAccount)
            .options(selectinload(CloudAccount.credential))
            .where(
                CloudAccount.user_id == user.id,
                CloudAccount.provider == "mega",
                CloudAccount.provider_account_id == payload.email,
            )
        )
        account = existing_result.scalar_one_or_none()
    account_id = account.id if account is not None else uuid.uuid4()
    connect_key = str(account_id)
    try:
        connected = await _authenticate(payload, provider, connect_key, use_password_login)
    except ProviderError as exc:
        raise _provider_http_error(exc) from exc

    if account is None:
        existing_result = await db.execute(
            select(CloudAccount)
            .options(selectinload(CloudAccount.credential))
            .where(
                CloudAccount.user_id == user.id,
                CloudAccount.provider == "mega",
                CloudAccount.provider_account_id == connected.provider_account_id,
            )
        )
        account = existing_result.scalar_one_or_none()
    created = account is None
    if account is None:
        account = CloudAccount(
            id=account_id,
            user_id=user.id,
            provider="mega",
            display_name=await _available_display_name(db, user.id, payload.display_name, None),
            provider_account_id=connected.provider_account_id,
            status="connected",
            enabled=True,
        )
        db.add(account)
        try:
            await db.flush()
        except IntegrityError:
            # Two connects racing for the same free alias: the loser retries
            # rather than surfacing a database error.
            await db.rollback()
            raise HTTPException(
                status_code=409, detail="That alias was just taken, please try again"
            ) from None
    else:
        account.display_name = await _available_display_name(
            db, user.id, payload.display_name, account.id
        )
        account.status = "connected"
        account.enabled = True
        account.last_error_code = None
        account.last_error_message = None

    encryption = CredentialEncryptionService(get_settings().app_secret_key)
    provider_session = connected.session
    encrypted = encryption.encrypt(provider_session, _mega_context(account.id))
    provider_session = ""
    del provider_session
    if created:
        db.add(
            CloudCredential(
                account_id=account.id,
                credential_type=_MEGA_CREDENTIAL_TYPE,
                encrypted_payload=encrypted,
                key_version=1,
                credential_version=1,
            )
        )
    elif account.credential is not None:
        account.credential.encrypted_payload = encrypted
        account.credential.credential_version += 1
    else:
        raise HTTPException(status_code=500, detail="Cloud credential is missing")
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        try:
            await provider.disconnect(connected.session, connect_key)
        except ProviderError:
            pass
        winner = await db.execute(
            select(CloudAccount).where(
                CloudAccount.user_id == user.id,
                CloudAccount.provider == "mega",
                CloudAccount.provider_account_id == connected.provider_account_id,
            )
        )
        account = winner.scalar_one_or_none()
        if account is None:
            raise HTTPException(status_code=409, detail="Cloud account already connected") from None
        created = False
    del connected
    await db.refresh(account)
    response = _response(account, provider)
    if not created:
        # Idempotent repeats return the existing resource rather than exposing a duplicate.
        return response
    return response


@router.get("/{account_id}", response_model=CloudAccountResponse)
async def get_account(
    account_id: uuid.UUID, user: CurrentUser, db: Db, providers: Providers
) -> CloudAccountResponse:
    account = await _owned_account(db, user.id, account_id)
    return _response(account, providers.get(account.provider))


@router.patch("/{account_id}", response_model=CloudAccountResponse)
async def update_account(
    account_id: uuid.UUID,
    payload: CloudAccountUpdateRequest,
    user: CurrentUser,
    db: Db,
    providers: Providers,
    _: Annotated[None, Depends(require_csrf)],
) -> CloudAccountResponse:
    account = await _owned_account(db, user.id, account_id)
    if payload.display_name is not None and payload.display_name != account.display_name:
        duplicate = await db.scalar(
            select(CloudAccount.id).where(
                CloudAccount.user_id == user.id,
                CloudAccount.display_name == payload.display_name,
                CloudAccount.id != account.id,
            )
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="Alias already in use")
        account.display_name = payload.display_name
    if payload.enabled is not None:
        account.enabled = payload.enabled
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Alias already in use") from None
    await db.refresh(account)
    return _response(account, providers.get(account.provider))


@router.post("/{account_id}/test", response_model=CloudAccountResponse)
async def test_account(
    account_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    providers: Providers,
    _: Annotated[None, Depends(require_csrf)],
) -> CloudAccountResponse:
    account = await _owned_account(db, user.id, account_id)
    provider = providers.get(account.provider)
    encryption = CredentialEncryptionService(get_settings().app_secret_key)
    session = encryption.decrypt(_credential(account).encrypted_payload, _context(account))
    try:
        await provider.check_connection(session, str(account.id))
    except ProviderError as exc:
        account.status = "reauth_required" if exc.code == "REAUTH_REQUIRED" else "degraded"
        account.last_error_code = exc.code
        account.last_error_message = exc.safe_message
        account.last_checked_at = datetime.now(UTC)
        await db.commit()
        raise _provider_http_error(exc) from exc
    finally:
        session = ""
        del session
    account.status = "connected"
    account.last_error_code = None
    account.last_error_message = None
    account.last_checked_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(account)
    return _response(account, provider)


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect_account(
    account_id: uuid.UUID,
    user: CurrentUser,
    db: Db,
    providers: Providers,
    _: Annotated[None, Depends(require_csrf)],
) -> None:
    account = await _owned_account(db, user.id, account_id)
    if account_id in cache_cleanup.syncing or account_id in cache_cleanup.disconnecting:
        raise HTTPException(409, "Account is busy. Retry after the current operation finishes.")
    cache_cleanup.disconnecting.add(account_id)
    try:
        await _disconnect(account, db, providers)
    finally:
        cache_cleanup.disconnecting.discard(account_id)


async def _disconnect(account: CloudAccount, db: Db, providers: Providers) -> None:
    account_id = account.id
    provider = providers.get(account.provider)
    encryption = CredentialEncryptionService(get_settings().app_secret_key)
    cached = await cache_cleanup.account_entries(db, account_id)
    for file_id in cached:
        await media_filler.stop_filler(file_id)
    session = encryption.decrypt(_credential(account).encrypted_payload, _context(account))
    try:
        await provider.disconnect(session, str(account.id))
    except ProviderSessionError:
        # The session has already expired. There is nothing left to revoke.
        pass
    except ProviderError as exc:
        raise _provider_http_error(exc) from exc
    finally:
        session = ""
        del session
    # Use the schema's cascading foreign keys instead of loading every file,
    # thumbnail and playback record into the ORM for a large account.
    cached.update(await cache_cleanup.account_entries(db, account_id))
    await db.execute(delete(CloudAccount).where(CloudAccount.id == account_id))
    await db.commit()
    await cache_cleanup.discard_files(cached)
    throughput.forget(account_id)
