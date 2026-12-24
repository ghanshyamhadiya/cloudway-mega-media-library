import asyncio
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from app.providers.base import ProviderUnavailableError
from app.providers.mega import AsyncioProcessRunner, MegaCmdProvider, ProcessResult


async def test_real_runner_supports_windows_event_loop() -> None:
    result = await AsyncioProcessRunner().run(
        Path(sys.executable),
        ("-c", "print('subprocess-ok')"),
        stdin=None,
        timeout_seconds=5,
        env=os.environ,
    )

    assert result.returncode == 0
    assert result.stdout.strip() == "subprocess-ok"
    assert result.stderr == ""


class RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[Path, tuple[str, ...], str | None, Mapping[str, str]]] = []

    async def run(
        self,
        executable: Path,
        args: Sequence[str],
        *,
        stdin: str | None,
        timeout_seconds: float,
        env: Mapping[str, str],
    ) -> ProcessResult:
        del timeout_seconds
        self.calls.append((executable, tuple(args), stdin, env))
        outputs = {
            "login": "",
            "whoami": "Account e-mail: account@example.test\n",
            "session": "opaque-session\n",
            "logout": "",
            "quit": "",
        }
        return ProcessResult(0, outputs[args[0]], "")


@pytest.fixture
def windows_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    # Exercise Windows command sequences with fake runners on every CI host.
    monkeypatch.setattr("app.providers.mega._IS_WINDOWS", True)


async def test_native_provider_rejects_non_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.providers.mega._IS_WINDOWS", False)
    runner = RecordingRunner()
    provider = MegaCmdProvider(Path("MEGAcmd"), True, 5, runner)
    with pytest.raises(ProviderUnavailableError):
        await provider.import_current_session("account-key")
    assert not runner.calls


@pytest.mark.usefixtures("windows_provider")
async def test_import_reads_current_session_without_credentials() -> None:
    runner = RecordingRunner()
    provider = MegaCmdProvider(Path("C:/MEGAcmd"), True, 5, runner)

    result = await provider.import_current_session("account-key")

    assert result.provider_account_id == "account@example.test"
    assert result.session == "opaque-session"
    assert [call[1][0] for call in runner.calls] == ["whoami", "session", "quit"]
    assert all(call[2] is None for call in runner.calls)
    assert all("MEGACMD_WORKING_FOLDER_SUFFIX" not in call[3] for call in runner.calls)


@pytest.mark.usefixtures("windows_provider")
async def test_health_check_preserves_session_and_disconnect_invalidates_it() -> None:
    runner = RecordingRunner()
    provider = MegaCmdProvider(Path("C:/MEGAcmd"), True, 5, runner)

    await provider.check_connection("opaque-session", "account-key")
    assert [call[1][0] for call in runner.calls] == ["quit", "login", "whoami", "quit"]
    assert "logout" not in [call[1][0] for call in runner.calls]

    runner.calls.clear()
    await provider.disconnect("opaque-session", "account-key")
    assert [call[1][0] for call in runner.calls] == ["quit", "login", "logout", "quit"]


class ConcurrencyRunner(RecordingRunner):
    active = 0
    maximum_active = 0

    async def run(
        self,
        executable: Path,
        args: Sequence[str],
        *,
        stdin: str | None,
        timeout_seconds: float,
        env: Mapping[str, str],
    ) -> ProcessResult:
        type(self).active += 1
        type(self).maximum_active = max(type(self).maximum_active, type(self).active)
        await asyncio.sleep(0.01)
        try:
            return await super().run(
                executable,
                args,
                stdin=stdin,
                timeout_seconds=timeout_seconds,
                env=env,
            )
        finally:
            type(self).active -= 1


@pytest.mark.usefixtures("windows_provider")
async def test_all_accounts_use_process_wide_serialization() -> None:
    ConcurrencyRunner.active = 0
    ConcurrencyRunner.maximum_active = 0
    first = MegaCmdProvider(Path("C:/MEGAcmd"), True, 5, ConcurrencyRunner())
    second = MegaCmdProvider(Path("C:/MEGAcmd"), True, 5, ConcurrencyRunner())

    await asyncio.gather(
        first.import_current_session("first"),
        second.import_current_session("second"),
    )

    assert ConcurrencyRunner.maximum_active == 1
