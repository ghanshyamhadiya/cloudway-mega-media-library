import asyncio
import hashlib
import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.providers.base import (
    ConnectedIdentity,
    ConnectionHealth,
    ProviderAuthenticationError,
    ProviderCapabilities,
    ProviderError,
    ProviderSessionError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RootItem,
)

# Installed MEGAcmd 2.5.2 uses a shared named pipe even with suffixed working folders.
# Every operation is therefore serialized process-wide; this is not production concurrency.
_MEGA_OPERATION_LOCK = asyncio.Lock()
if sys.platform == "win32":
    _CREATION_FLAGS = subprocess.CREATE_NO_WINDOW
else:
    _CREATION_FLAGS = 0
_IS_WINDOWS = sys.platform == "win32"
_EMAIL_PATTERN = re.compile(r"[^\s:@]+@[^\s@]+")
_REDACTION = "[REDACTED]"


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    stdout: str
    stderr: str


class ProcessRunner(Protocol):
    async def run(
        self,
        executable: Path,
        args: Sequence[str],
        *,
        stdin: str | None,
        timeout_seconds: float,
        env: Mapping[str, str],
    ) -> ProcessResult: ...


class AsyncioProcessRunner:
    async def run(
        self,
        executable: Path,
        args: Sequence[str],
        *,
        stdin: str | None,
        timeout_seconds: float,
        env: Mapping[str, str],
    ) -> ProcessResult:
        def execute() -> subprocess.CompletedProcess[str]:
            return subprocess.run(  # noqa: S603
                [str(executable), *args],
                input=stdin,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                env=dict(env),
                shell=False,
                check=False,
                creationflags=_CREATION_FLAGS,
            )

        try:
            completed = await asyncio.to_thread(execute)
        except subprocess.TimeoutExpired as exc:
            raise ProviderTimeoutError from exc
        except OSError as exc:
            raise ProviderUnavailableError from exc
        return ProcessResult(completed.returncode, completed.stdout, completed.stderr)


def deterministic_account_suffix(account_key: str) -> str:
    return hashlib.sha256(account_key.encode("utf-8")).hexdigest()[:20]


def redact_output(value: str, secrets: Sequence[str]) -> str:
    redacted = value
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, _REDACTION)
    return redacted[:2000]


def extract_provider_identity(value: str) -> str | None:
    match = _EMAIL_PATTERN.search(value)
    return match.group(0).lower() if match else None


class MegaCmdProvider:
    provider = "mega"
    capabilities = ProviderCapabilities(
        check_connection=True,
        disconnect=True,
        list_root=False,
    )

    def __init__(
        self,
        executable_directory: Path,
        enabled: bool,
        command_timeout_seconds: float,
        runner: ProcessRunner | None = None,
    ) -> None:
        self._executable = executable_directory / "MEGAclient.exe"
        self._enabled = enabled
        self._timeout = command_timeout_seconds
        self._runner = runner or AsyncioProcessRunner()

    def _environment(self, account_key: str) -> dict[str, str]:
        env = dict(os.environ)
        env["MEGACMD_WORKING_FOLDER_SUFFIX"] = deterministic_account_suffix(account_key)
        return env

    async def _command(
        self,
        command: str,
        *args: str,
        account_key: str,
        stdin: str | None = None,
        sensitive: Sequence[str] = (),
    ) -> ProcessResult:
        result = await self._runner.run(
            self._executable,
            (command, *args),
            stdin=stdin,
            timeout_seconds=self._timeout,
            env=self._environment(account_key),
        )
        return ProcessResult(
            result.returncode,
            redact_output(result.stdout, sensitive),
            redact_output(result.stderr, sensitive),
        )

    async def _global_command(self, command: str) -> ProcessResult:
        result = await self._runner.run(
            self._executable,
            (command,),
            stdin=None,
            timeout_seconds=self._timeout,
            env=dict(os.environ),
        )
        return ProcessResult(
            result.returncode,
            redact_output(result.stdout, ()),
            redact_output(result.stderr, ()),
        )

    def _ensure_enabled(self) -> None:
        if not self._enabled or not _IS_WINDOWS:
            raise ProviderUnavailableError

    async def _stop_active_server(self, account_key: str) -> None:
        try:
            await self._command("quit", account_key=account_key)
        except ProviderError:
            pass

    async def import_current_session(self, account_key: str) -> ConnectedIdentity:
        del account_key
        self._ensure_enabled()
        async with _MEGA_OPERATION_LOCK:
            try:
                identity = await self._global_command("whoami")
                session_result = await self._global_command("session")
                if identity.returncode != 0 or session_result.returncode != 0:
                    raise ProviderAuthenticationError
                provider_id = extract_provider_identity(identity.stdout)
                session = session_result.stdout.strip()
                if provider_id is None or not session:
                    raise ProviderAuthenticationError
                return ConnectedIdentity(provider_account_id=provider_id, session=session)
            finally:
                await self._global_command("quit")

    async def check_connection(self, session: str, account_key: str) -> ConnectionHealth:
        self._ensure_enabled()
        async with _MEGA_OPERATION_LOCK:
            await self._stop_active_server(account_key)
            try:
                login = await self._command(
                    "login", session, account_key=account_key, sensitive=(session,)
                )
                if login.returncode != 0:
                    raise ProviderSessionError
                result = await self._command("whoami", account_key=account_key)
                if result.returncode != 0 or extract_provider_identity(result.stdout) is None:
                    raise ProviderSessionError
                return ConnectionHealth(healthy=True)
            finally:
                await self._stop_active_server(account_key)

    async def disconnect(self, session: str, account_key: str) -> None:
        self._ensure_enabled()
        async with _MEGA_OPERATION_LOCK:
            await self._stop_active_server(account_key)
            try:
                login = await self._command(
                    "login", session, account_key=account_key, sensitive=(session,)
                )
                if login.returncode != 0:
                    return
                logout = await self._command("logout", account_key=account_key)
                if logout.returncode != 0:
                    raise ProviderError
            finally:
                await self._stop_active_server(account_key)

    async def list_root(self, session: str, account_key: str) -> list[RootItem]:
        del session, account_key
        raise ProviderUnavailableError
