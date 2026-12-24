"""Internal-only MEGAcmd bridge.

Exposed on the compose network only. Never publish this port: it accepts MEGA
passwords in request bodies and returns opaque MEGA session tokens.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import math
import os
import re
import socket
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

LOGGER = logging.getLogger("mega_service")
# httpx's INFO request log includes the complete URL, whose WebDAV path is an
# unauthenticated capability token. Keep the upstream URL out of all logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

DATA_ROOT = Path(os.environ.get("MEGA_DATA_ROOT", "/data"))
BIN_DIR = Path(os.environ.get("MEGA_BIN_DIR", "/usr/bin"))
COMMAND_TIMEOUT_SECONDS = float(os.environ.get("MEGA_COMMAND_TIMEOUT_SECONDS", "120"))

REDACTION = "[REDACTED]"
# Applies to logged or surfaced text only, never to output that gets parsed.
MAX_OUTPUT_CHARS = 2000
# A folder listing grows with the number of children and the length of their
# names, so it needs real headroom; this only guards against runaway replies.
MAX_COMMAND_OUTPUT_BYTES = 32 * 1024 * 1024
EMAIL_PATTERN = re.compile(r"[^\s:@]+@[^\s@]+")
HTTP_URL_PATTERN = re.compile(r"https?://[^\s]+")
CONTENT_CHUNK_SIZE = 256 * 1024
AUTH_CACHE_SECONDS = 30.0
WEBDAV_CACHE_SECONDS = 60.0
MAX_CACHED_URLS = 1024
MAX_CONTENT_CLIENTS = 128
MAX_CONTENT_RESUMES = 3
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_PROBE_BYTES = 512 * 1024
MAX_MEDIA_STDERR_BYTES = 64 * 1024
MEDIA_STOP_TIMEOUT_SECONDS = 3.0
MAX_MEDIA_STREAMS = 128
SAFE_VALUE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+ ,:/()-]{0,127}$")
TEXT_SUBTITLE_CODECS = frozenset(
    {
        "ass",
        "jacosub",
        "microdvd",
        "mov_text",
        "mpl2",
        "pjs",
        "realtext",
        "sami",
        "ssa",
        "srt",
        "stl",
        "subrip",
        "subviewer",
        "subviewer1",
        "text",
        "vplayer",
        "webvtt",
    }
)
IMAGE_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)

_account_locks: dict[str, asyncio.Lock] = {}
_account_locks_guard = asyncio.Lock()
_media_processes: dict[str, tuple[asyncio.subprocess.Process, str, str]] = {}
_media_processes_guard = asyncio.Lock()

_verified_sessions: dict[Path, tuple[str, str, float]] = {}
_webdav_urls: dict[tuple[Path, str, str], tuple[str, float]] = {}
_content_clients: dict[Path, tuple[httpx.AsyncClient, int]] = {}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        clients = list(_content_clients.values())
        _content_clients.clear()
        _verified_sessions.clear()
        _webdav_urls.clear()
        for client, _users in clients:
            await client.aclose()


app = FastAPI(
    title="MEGA internal bridge",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


class ConnectRequest(BaseModel):
    account_key: str = Field(min_length=1, max_length=256)
    email: str = Field(min_length=3, max_length=320)
    password: SecretStr = Field(min_length=1)


class ConnectResponse(BaseModel):
    provider_account_id: str
    session: str


class SessionRequest(BaseModel):
    account_key: str = Field(min_length=1, max_length=256)
    session: SecretStr = Field(min_length=1)


class CheckResponse(BaseModel):
    healthy: bool


class ListRequest(SessionRequest):
    path: str = Field(default="/", min_length=1, max_length=4096)


class ContentRequest(ListRequest):
    offset: int = Field(default=0, ge=0)
    length: int | None = Field(default=None, gt=0)


class MediaRequest(ListRequest):
    model_config = ConfigDict(extra="forbid")
    operation_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


class MediaCancelRequest(SessionRequest):
    operation_id: str = Field(pattern=r"^[0-9a-f-]{36}$")


class SubtitleRequest(MediaRequest):
    stream_index: int | None = Field(default=None, ge=0, le=65535)


class SubtitleStream(BaseModel):
    index: int
    codec: str
    language: str | None
    label: str | None
    text_based: bool


class ProbeResponse(BaseModel):
    format_name: str | None
    duration_ms: int | None
    width: int | None
    height: int | None
    video_codec: str | None
    audio_codec: str | None
    bit_rate: int | None
    frame_rate: float | None
    subtitle_tracks: list[SubtitleStream]


class ThumbnailRequest(ListRequest):
    """Requests MEGA's own stored image for a file.

    MEGA generates these on upload, so no frame extraction or full-file
    transfer is needed. ``prefer_preview`` asks for the larger preview image
    first and falls back to the small thumbnail.
    """

    prefer_preview: bool = Field(default=False)


class ListItem(BaseModel):
    provider_id: str
    name: str
    path: str
    parent_path: str | None
    is_folder: bool
    size_bytes: int | None
    modified_at: datetime | None
    mime_type: str | None = None


def remote_child_path(parent: str, name: str) -> str:
    return f"/{name}" if parent == "/" else f"{parent.rstrip('/')}/{name}"


def parse_list_output(output: str, parent_path: str) -> list[ListItem]:
    """Parse the MEGAcmd 2.5.2.1 long-list format strictly."""
    lines = output.splitlines()
    header = next(
        (
            index
            for index, line in enumerate(lines)
            if line.strip().startswith("FLAGS VERS")
        ),
        None,
    )
    # A command-server preamble is free-form. Once the header appears every
    # nonblank row must satisfy the pinned format; fixture rows may omit it.
    data_lines = lines[header + 1 :] if header is not None else lines
    items: list[ListItem] = []
    for raw_line in data_lines:
        line = raw_line.strip()
        if not line:
            continue
        columns = line.split(maxsplit=5)
        if len(columns) != 6:
            raise ValueError("Malformed MEGA listing row")
        flags, _versions, size, date, handle, name = columns
        if not flags or flags[0] not in {"d", "-"}:
            raise ValueError("Invalid MEGA item flags")
        if not handle.startswith("H:") or len(handle) <= 2 or not name:
            raise ValueError("Invalid MEGA item identity")
        is_folder = flags[0] == "d"
        if size == "-":
            size_bytes = None
        else:
            try:
                size_bytes = int(size)
            except ValueError as exc:
                raise ValueError("Invalid MEGA item size") from exc
            if size_bytes < 0:
                raise ValueError("Invalid MEGA item size")
        if is_folder and size_bytes is not None:
            raise ValueError("MEGA folder unexpectedly has a size")
        if not is_folder and size_bytes is None:
            raise ValueError("MEGA file is missing its size")
        modified_at = None
        if date != "-":
            try:
                modified_at = datetime.fromisoformat(date)  # Z suffix: Python 3.11+
            except ValueError as exc:
                raise ValueError("Invalid MEGA item date") from exc
        items.append(
            ListItem(
                provider_id=handle[2:],
                name=name,
                path=remote_child_path(parent_path, name),
                parent_path=None if parent_path == "/" else parent_path,
                is_folder=is_folder,
                size_bytes=size_bytes,
                modified_at=modified_at,
            )
        )
    return items


def redact(value: str, secrets: Sequence[str]) -> str:
    """Removes known secrets from command output.

    This must not shorten the value: folder listings are parsed from stdout, and
    cutting them mid-row corrupts the listing (or worse, silently drops files
    when the cut lands on a line boundary). Use ``trim_for_log`` when the text is
    only going to be logged or returned in an error message.
    """
    redacted = value
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, REDACTION)
    return redacted


def trim_for_log(value: str) -> str:
    """Bounds command output for logging and strips account identifiers."""
    scrubbed = HTTP_URL_PATTERN.sub(REDACTION, EMAIL_PATTERN.sub(REDACTION, value))
    return scrubbed[:MAX_OUTPUT_CHARS].strip()


def account_home(account_key: str) -> Path:
    digest = hashlib.sha256(account_key.encode("utf-8")).hexdigest()[:20]
    home = DATA_ROOT / digest
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    home.chmod(0o700)
    return home


async def account_lock(account_key: str) -> asyncio.Lock:
    async with _account_locks_guard:
        lock = _account_locks.get(account_key)
        if lock is None:
            lock = asyncio.Lock()
            _account_locks[account_key] = lock
        return lock


def extract_email(value: str) -> str | None:
    match = EMAIL_PATTERN.search(value)
    return match.group(0).strip().lower() if match else None


def extract_session(value: str) -> str | None:
    for line in value.splitlines():
        candidate = line.strip()
        if not candidate:
            continue
        token = candidate.split()[-1]
        if len(token) >= 16 and "@" not in token:
            return token
    return None


async def run_command(
    command: str,
    *args: str,
    home: Path,
    stdin: str | None = None,
    sensitive: Sequence[str] = (),
) -> CommandResult:
    executable = BIN_DIR / command
    env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C.UTF-8",
    }
    try:
        process = await asyncio.create_subprocess_exec(
            str(executable),
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=str(home),
        )
    except OSError as exc:
        LOGGER.warning("MEGA command %s could not be started", command)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The MEGA runtime is unavailable",
        ) from exc

    payload = stdin.encode("utf-8") if stdin is not None else None
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(input=payload), timeout=COMMAND_TIMEOUT_SECONDS
        )
    except TimeoutError as exc:
        process.kill()
        await process.wait()
        LOGGER.warning("MEGA command %s timed out", command)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="The MEGA runtime did not respond in time",
        ) from exc

    # Refuse an implausibly large reply instead of quietly cutting it: a partial
    # listing either fails to parse or, when the cut lands on a line boundary,
    # looks like a folder that genuinely lost files.
    if len(stdout) > MAX_COMMAND_OUTPUT_BYTES:
        LOGGER.warning("MEGA command %s returned an oversized reply", command)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="MEGA returned more data than can be processed",
        )

    return CommandResult(
        returncode=process.returncode if process.returncode is not None else 1,
        stdout=redact(stdout.decode("utf-8", errors="replace"), sensitive),
        stderr=redact(stderr.decode("utf-8", errors="replace"), sensitive),
    )


def sniff_image_type(data: bytes) -> str | None:
    """Returns a safe image content type, or None when the bytes are not an image.

    MEGA currently stores WebP, but the format is not documented as stable, so
    every response is sniffed instead of assuming one type.
    """
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    for signature, content_type in IMAGE_SIGNATURES:
        if data.startswith(signature):
            return content_type
    return None


async def read_provider_image(
    home: Path, command: str, remote_path: str, session: str
) -> tuple[bytes, str] | None:
    """Downloads a MEGA-generated image to a private temporary file and reads it."""
    target = home / f"image-{os.urandom(8).hex()}"
    try:
        result = await run_command(
            command, remote_path, str(target), home=home, sensitive=(session,)
        )
        if result.returncode != 0 or not target.exists():
            return None
        if target.stat().st_size > MAX_IMAGE_BYTES:
            LOGGER.warning("MEGA returned an oversized image for %s", command)
            return None
        data = target.read_bytes()
    finally:
        target.unlink(missing_ok=True)
    if not data:
        return None
    content_type = sniff_image_type(data)
    if content_type is None:
        LOGGER.warning("MEGA returned a non-image payload for %s", command)
        return None
    return data, content_type


def allocate_loopback_port() -> int:
    # MEGAcmd accepts only a port number, so the reservation must be released
    # before it starts listening. This leaves a small unavoidable bind race.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        return int(reservation.getsockname()[1])


def extract_webdav_url(output: str) -> str | None:
    candidates = HTTP_URL_PATTERN.findall(output)
    if len(candidates) != 1:
        return None
    candidate = candidates[0]
    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or port <= 0
        or parsed.username is not None
        or parsed.password is not None
        or not parsed.path.startswith("/")
        or parsed.query
        or parsed.fragment
    ):
        return None
    return candidate


def create_content_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=10.0),
        limits=httpx.Limits(
            max_connections=16, max_keepalive_connections=4, keepalive_expiry=30.0
        ),
        trust_env=False,
    )


def invalidate_account(home: Path) -> None:
    _verified_sessions.pop(home, None)
    for key in list(_webdav_urls):
        if key[0] == home:
            _webdav_urls.pop(key, None)


def session_digest(session: str) -> str:
    return hashlib.sha256(session.encode()).hexdigest()


async def borrow_content_client(home: Path) -> httpx.AsyncClient:
    existing = _content_clients.get(home)
    if existing is not None:
        client, users = existing
        _content_clients[home] = (client, users + 1)
        return client
    retired = None
    if len(_content_clients) >= MAX_CONTENT_CLIENTS:
        idle = next(
            (key for key, (_, users) in _content_clients.items() if not users), None
        )
        if idle is None:
            raise HTTPException(503, "MEGA streaming is busy")
        retired, _users = _content_clients.pop(idle)
    if retired is not None:
        await retired.aclose()
        return await borrow_content_client(home)
    client = create_content_client()
    _content_clients[home] = (client, 1)
    return client


def release_content_client(home: Path, client: httpx.AsyncClient) -> None:
    existing = _content_clients.get(home)
    if existing is not None and existing[0] is client:
        _content_clients[home] = (client, max(0, existing[1] - 1))


async def configure_webdav(home: Path, path: str, session: str) -> str:
    """Configure private WebDAV and return its capability only to local callers."""
    now = time.monotonic()
    key = (home, path, session_digest(session))
    cached = _webdav_urls.get(key)
    if cached is not None and cached[1] > now:
        return cached[0]
    for expired in list(_webdav_urls):
        if _webdav_urls[expired][1] <= now:
            _webdav_urls.pop(expired, None)
    webdav: CommandResult | None = None
    for _attempt in range(2):
        port = allocate_loopback_port()
        webdav = await run_command(
            "mega-webdav", path, f"--port={port}", home=home, sensitive=(session,)
        )
        if webdav.returncode == 0:
            break
        LOGGER.warning(
            "mega-webdav exited with %d: %s",
            webdav.returncode,
            trim_for_log(webdav.stderr),
        )
    if webdav is None or webdav.returncode != 0:
        invalidate_account(home)
        if await current_identity(home, (session,)) is None:
            raise HTTPException(401, "The MEGA connection must be reconnected")
        raise HTTPException(502, "MEGA could not serve this file")
    url = extract_webdav_url(webdav.stdout)
    if url is None:
        raise HTTPException(502, "MEGA returned an invalid WebDAV endpoint")
    if len(_webdav_urls) >= MAX_CACHED_URLS:
        _webdav_urls.pop(next(iter(_webdav_urls)))
    _webdav_urls[key] = (url, time.monotonic() + WEBDAV_CACHE_SECONDS)
    return url


def media_environment(home: Path) -> dict[str, str]:
    return {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C.UTF-8",
    }


async def start_media_process(
    command: str, *args: str, home: Path
) -> asyncio.subprocess.Process:
    try:
        return await asyncio.create_subprocess_exec(
            str(BIN_DIR / command),
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=media_environment(home),
            cwd=str(home),
        )
    except OSError as exc:
        LOGGER.warning("The media runtime could not be started")
        raise HTTPException(503, "The media runtime is unavailable") from exc


async def read_bounded(
    stream: asyncio.StreamReader | None, limit: int, *, reject_overflow: bool
) -> tuple[bytes, bool]:
    if stream is None:
        return b"", False
    output = bytearray()
    overflow = False
    while True:
        chunk = await stream.read(CONTENT_CHUNK_SIZE)
        if not chunk:
            break
        remaining = limit - len(output)
        if remaining > 0:
            output.extend(chunk[:remaining])
        if len(chunk) > max(remaining, 0):
            overflow = True
        if overflow and reject_overflow:
            # Keep draining so a verbose child cannot deadlock before cleanup.
            continue
    return bytes(output), overflow


async def terminate_media_process(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=MEDIA_STOP_TIMEOUT_SECONDS)
    except TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            return
        await process.wait()


def safe_probe_string(value: object, *, required: bool = False) -> str | None:
    if not isinstance(value, str):
        if required:
            raise ValueError("Missing probe string")
        return None
    normalized = value.strip()
    if not normalized or SAFE_VALUE_PATTERN.fullmatch(normalized) is None:
        if required:
            raise ValueError("Invalid probe string")
        return None
    return normalized.lower()


def safe_probe_label(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    if not normalized or len(normalized) > 128 or not normalized.isprintable():
        return None
    return normalized


def safe_nonnegative_int(value: object, maximum: int) -> int | None:
    if value is None or value == "N/A":
        return None
    if isinstance(value, bool):
        raise TypeError("Invalid numeric probe value")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid numeric probe value") from exc
    if number < 0 or number > maximum:
        raise ValueError("Out-of-range probe value")
    return number


def safe_duration_ms(value: object) -> int | None:
    if value is None or value == "N/A":
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid media duration") from exc
    if not math.isfinite(seconds) or seconds < 0 or seconds > 315_576_000:
        raise ValueError("Invalid media duration")
    return round(seconds * 1000)


def safe_frame_rate(value: object) -> float | None:
    if not isinstance(value, str) or value in {"", "0/0", "N/A"}:
        return None
    try:
        numerator, denominator = value.split("/", 1)
        rate = float(numerator) / float(denominator)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError("Invalid media frame rate") from exc
    if not math.isfinite(rate) or rate <= 0 or rate > 1000:
        raise ValueError("Invalid media frame rate")
    return round(rate, 6)


def parse_probe_output(output: bytes) -> ProbeResponse:
    try:
        raw = json.loads(output.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Malformed ffprobe output") from exc
    if not isinstance(raw, dict):
        raise TypeError("Malformed ffprobe output")
    raw_format = raw.get("format", {})
    raw_streams = raw.get("streams", [])
    if not isinstance(raw_format, dict) or not isinstance(raw_streams, list):
        raise TypeError("Malformed ffprobe output")
    if len(raw_streams) > MAX_MEDIA_STREAMS:
        raise ValueError("Too many media streams")

    format_name = safe_probe_string(raw_format.get("format_name"))
    duration_ms = safe_duration_ms(raw_format.get("duration"))
    bit_rate = safe_nonnegative_int(raw_format.get("bit_rate"), 10**12)
    width: int | None = None
    height: int | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    frame_rate: float | None = None
    subtitle_tracks: list[SubtitleStream] = []
    seen_indices: set[int] = set()

    for raw_stream in raw_streams:
        if not isinstance(raw_stream, dict):
            raise TypeError("Malformed media stream")
        index = safe_nonnegative_int(raw_stream.get("index"), 65535)
        stream_type = safe_probe_string(raw_stream.get("codec_type"), required=True)
        codec = safe_probe_string(raw_stream.get("codec_name"))
        if index is None or index in seen_indices:
            raise ValueError("Invalid media stream index")
        seen_indices.add(index)
        if stream_type == "video" and video_codec is None:
            video_codec = codec
            width = safe_nonnegative_int(raw_stream.get("width"), 32768)
            height = safe_nonnegative_int(raw_stream.get("height"), 32768)
            frame_rate = safe_frame_rate(raw_stream.get("avg_frame_rate"))
            if frame_rate is None:
                frame_rate = safe_frame_rate(raw_stream.get("r_frame_rate"))
        elif stream_type == "audio" and audio_codec is None:
            audio_codec = codec
        elif stream_type == "subtitle":
            if codec is None:
                raise ValueError("Subtitle codec is missing")
            tags = raw_stream.get("tags", {})
            if not isinstance(tags, dict):
                raise ValueError("Malformed subtitle tags")
            language = safe_probe_string(tags.get("language"))
            subtitle_tracks.append(
                SubtitleStream(
                    index=index,
                    codec=codec,
                    language=language,
                    label=safe_probe_label(tags.get("title")),
                    text_based=codec in TEXT_SUBTITLE_CODECS,
                )
            )

    return ProbeResponse(
        format_name=format_name,
        duration_ms=duration_ms,
        width=width,
        height=height,
        video_codec=video_codec,
        audio_codec=audio_codec,
        bit_rate=bit_rate,
        frame_rate=frame_rate,
        subtitle_tracks=subtitle_tracks,
    )


async def probe_webdav(home: Path, url: str, session: str) -> ProbeResponse:
    process = await start_media_process(
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        url,
        home=home,
    )
    stdout_task = asyncio.create_task(
        read_bounded(process.stdout, MAX_PROBE_BYTES, reject_overflow=True)
    )
    stderr_task = asyncio.create_task(
        read_bounded(process.stderr, MAX_MEDIA_STDERR_BYTES, reject_overflow=False)
    )
    try:
        await asyncio.wait_for(process.wait(), timeout=COMMAND_TIMEOUT_SECONDS)
        (stdout, overflow), (stderr, _) = await asyncio.gather(stdout_task, stderr_task)
        # Redaction occurs even though detailed tool output is deliberately not logged.
        redact(stderr.decode("utf-8", errors="replace"), (url, session))
        if process.returncode != 0 or overflow:
            raise HTTPException(422, "This media file could not be inspected")
        try:
            return parse_probe_output(stdout)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                502, "The media runtime returned malformed data"
            ) from exc
    except TimeoutError as exc:
        raise HTTPException(504, "Media inspection timed out") from exc
    finally:
        await terminate_media_process(process)
        for task in (stdout_task, stderr_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)


async def stream_media_stdout(
    process: asyncio.subprocess.Process,
    stderr_task: asyncio.Task[tuple[bytes, bool]],
    lock: asyncio.Lock,
    url: str,
    session: str,
    operation_id: str | None = None,
) -> AsyncIterator[bytes]:
    try:
        if process.stdout is None:
            return
        while True:
            chunk = await process.stdout.read(CONTENT_CHUNK_SIZE)
            if not chunk:
                break
            yield chunk
        await process.wait()
        stderr, _ = await stderr_task
        redact(stderr.decode("utf-8", errors="replace"), (url, session))
        if process.returncode != 0:
            LOGGER.warning("The media conversion stream failed")
    except (OSError, RuntimeError):
        LOGGER.warning("The media conversion stream failed")
    finally:
        await terminate_media_process(process)
        if operation_id is not None:
            async with _media_processes_guard:
                _media_processes.pop(operation_id, None)
        if not stderr_task.done():
            stderr_task.cancel()
        await asyncio.gather(stderr_task, return_exceptions=True)
        lock.release()


async def stop_server(home: Path) -> None:
    invalidate_account(home)
    # Each account has an independent HOME and command server. Keep servers
    # persistent during normal operations and stop only after provider logout.
    try:
        await run_command("mega-quit", home=home)
    except HTTPException:
        LOGGER.warning("Stopping the MEGA command server failed")


async def current_identity(home: Path, sensitive: Sequence[str] = ()) -> str | None:
    # A freshly auto-started MEGAcmd server can reject the first client while
    # its local IPC socket is being created. Retry briefly rather than treating
    # that startup race as an expired provider session.
    for attempt in range(5):
        result = await run_command("mega-whoami", home=home, sensitive=sensitive)
        identity = extract_email(result.stdout) if result.returncode == 0 else None
        if identity is not None:
            return identity
        if attempt < 4:
            await asyncio.sleep(0.35)
    return None


async def ensure_authenticated(
    home: Path, session: str, *, cached: bool = False
) -> str | None:
    verified = _verified_sessions.get(home)
    digest = session_digest(session)
    if (
        cached
        and verified is not None
        and verified[0] == digest
        and verified[2] > time.monotonic()
    ):
        return verified[1]
    if verified is not None and verified[0] != digest:
        invalidate_account(home)
    # Starting any command restores the account-specific cached session. Avoid
    # calling mega-login when that succeeded: MEGAcmd reports "already logged
    # in" as a nonzero result, which previously produced false auth failures.
    identity = await current_identity(home, (session,))
    if identity is None:
        invalidate_account(home)
        login = await run_command(
            "mega-login", session, home=home, sensitive=(session,)
        )
        if login.returncode != 0:
            return None
        identity = await current_identity(home, (session,))
    if identity is not None:
        if verified is not None and verified[1] != identity:
            invalidate_account(home)
        if len(_verified_sessions) >= MAX_CONTENT_CLIENTS:
            _verified_sessions.pop(next(iter(_verified_sessions)))
        _verified_sessions[home] = (
            digest,
            identity,
            time.monotonic() + AUTH_CACHE_SECONDS,
        )
    return identity


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/connect", response_model=ConnectResponse)
async def connect(payload: ConnectRequest) -> ConnectResponse:
    lock = await account_lock(payload.account_key)
    password = payload.password.get_secret_value()
    async with lock:
        home = account_home(payload.account_key)
        invalidate_account(home)
        provider_account_id = await current_identity(home, (password,))
        if provider_account_id != payload.email.lower():
            if provider_account_id is not None:
                await run_command("mega-logout", home=home, sensitive=(password,))
            # MEGAcmd refuses to prompt without a TTY, so its documented
            # non-interactive email/password argv form is required here.
            login = await run_command(
                "mega-login",
                payload.email,
                password,
                home=home,
                sensitive=(password,),
            )
            if login.returncode != 0:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="MEGA authentication failed",
                )
            provider_account_id = await current_identity(home, (password,))
        session_result = await run_command(
            "mega-session", home=home, sensitive=(password,)
        )
        if session_result.returncode != 0:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="MEGA authentication failed",
            )
        session = extract_session(session_result.stdout)
        if provider_account_id is None or session is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="MEGA authentication failed",
            )
        return ConnectResponse(provider_account_id=provider_account_id, session=session)


@app.post("/check", response_model=CheckResponse)
async def check(payload: SessionRequest) -> CheckResponse:
    lock = await account_lock(payload.account_key)
    session = payload.session.get_secret_value()
    async with lock:
        home = account_home(payload.account_key)
        identity = await ensure_authenticated(home, session)
        return CheckResponse(healthy=identity is not None)


@app.post("/list", response_model=list[ListItem])
async def list_folder(payload: ListRequest) -> list[ListItem]:
    lock = await account_lock(payload.account_key)
    session = payload.session.get_secret_value()
    async with lock:
        home = account_home(payload.account_key)
        if await ensure_authenticated(home, session) is None:
            raise HTTPException(401, "The MEGA connection must be reconnected")
        result = await run_command(
            "mega-ls",
            "-l",
            "--show-handles",
            "--time-format=ISO6081_WITH_TIME",
            payload.path,
            home=home,
            sensitive=(session,),
        )
        if result.returncode != 0:
            LOGGER.warning(
                "mega-ls exited with %d: %s",
                result.returncode,
                trim_for_log(result.stderr),
            )
            raise HTTPException(502, "MEGA could not list this folder")
        try:
            return parse_list_output(result.stdout, payload.path)
        except ValueError as exc:
            # Without these numbers a listing failure gives nothing to work from.
            LOGGER.warning(
                "Malformed MEGA listing: %s (%d chars, %d lines)",
                exc,
                len(result.stdout),
                len(result.stdout.splitlines()),
            )
            raise HTTPException(502, "MEGA returned malformed listing data") from exc


@app.post("/thumbnail")
async def thumbnail(payload: ThumbnailRequest) -> Response:
    lock = await account_lock(payload.account_key)
    session = payload.session.get_secret_value()
    async with lock:
        home = account_home(payload.account_key)
        if await ensure_authenticated(home, session) is None:
            raise HTTPException(401, "The MEGA connection must be reconnected")
        commands = (
            ("mega-preview", "mega-thumbnail")
            if payload.prefer_preview
            else ("mega-thumbnail", "mega-preview")
        )
        for command in commands:
            image = await read_provider_image(home, command, payload.path, session)
            if image is not None:
                data, content_type = image
                return Response(
                    content=data,
                    media_type=content_type,
                    headers={"X-Mega-Image-Source": command.removeprefix("mega-")},
                )
        raise HTTPException(404, "MEGA has no stored image for this file")


@app.post("/probe", response_model=ProbeResponse)
async def probe(payload: MediaRequest) -> ProbeResponse:
    lock = await account_lock(payload.account_key)
    session = payload.session.get_secret_value()
    async with lock:
        home = account_home(payload.account_key)
        if await ensure_authenticated(home, session) is None:
            raise HTTPException(401, "The MEGA connection must be reconnected")
        url = await configure_webdav(home, payload.path, session)
        return await probe_webdav(home, url, session)


@app.post("/transcode")
async def transcode(payload: MediaRequest, request: Request) -> StreamingResponse:
    """Live-transcode the complete source to fragmented MP4 without seeking."""
    if request.headers.get("range") is not None:
        raise HTTPException(416, "Range is not supported for live transcoding")
    lock = await account_lock(payload.account_key)
    await lock.acquire()
    session = payload.session.get_secret_value()
    home = account_home(payload.account_key)
    try:
        if await ensure_authenticated(home, session) is None:
            raise HTTPException(401, "The MEGA connection must be reconnected")
        url = await configure_webdav(home, payload.path, session)
        process = await start_media_process(
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-nostdin",
            "-i",
            url,
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "zerolatency",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+frag_keyframe+empty_moov+default_base_moof",
            "-f",
            "mp4",
            "pipe:1",
            home=home,
        )
        stderr_task = asyncio.create_task(
            read_bounded(process.stderr, MAX_MEDIA_STDERR_BYTES, reject_overflow=False)
        )
        if payload.operation_id is not None:
            async with _media_processes_guard:
                _media_processes[payload.operation_id] = (
                    process,
                    payload.account_key,
                    hashlib.sha256(session.encode("utf-8")).hexdigest(),
                )
    except BaseException:
        lock.release()
        raise

    return StreamingResponse(
        stream_media_stdout(
            process, stderr_task, lock, url, session, payload.operation_id
        ),
        media_type="video/mp4",
        headers={"Accept-Ranges": "none", "Cache-Control": "no-store"},
    )


@app.post("/media-cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_media(payload: MediaCancelRequest) -> Response:
    async with _media_processes_guard:
        active = _media_processes.get(payload.operation_id)
    if active is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    process, account_key, session_hash = active
    supplied_hash = hashlib.sha256(
        payload.session.get_secret_value().encode("utf-8")
    ).hexdigest()
    if account_key != payload.account_key or not hmac.compare_digest(
        session_hash, supplied_hash
    ):
        raise HTTPException(404, "Media operation not found")
    await terminate_media_process(process)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/subtitle")
async def subtitle(payload: SubtitleRequest) -> StreamingResponse:
    """Extract one text subtitle stream as WebVTT without staging media."""
    lock = await account_lock(payload.account_key)
    await lock.acquire()
    session = payload.session.get_secret_value()
    home = account_home(payload.account_key)
    try:
        if await ensure_authenticated(home, session) is None:
            raise HTTPException(401, "The MEGA connection must be reconnected")
        url = await configure_webdav(home, payload.path, session)
        media_info = await probe_webdav(home, url, session)
        if payload.stream_index is None:
            track = next(
                (item for item in media_info.subtitle_tracks if item.text_based), None
            )
        else:
            track = next(
                (
                    item
                    for item in media_info.subtitle_tracks
                    if item.index == payload.stream_index
                ),
                None,
            )
        if track is None:
            raise HTTPException(404, "The requested subtitle stream was not found")
        if not track.text_based:
            raise HTTPException(415, "Image subtitle streams are not supported")
        process = await start_media_process(
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-nostdin",
            "-i",
            url,
            "-map",
            f"0:{track.index}",
            "-f",
            "webvtt",
            "pipe:1",
            home=home,
        )
        stderr_task = asyncio.create_task(
            read_bounded(process.stderr, MAX_MEDIA_STDERR_BYTES, reject_overflow=False)
        )
    except BaseException:
        lock.release()
        raise

    return StreamingResponse(
        stream_media_stdout(process, stderr_task, lock, url, session),
        media_type="text/vtt; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/content")
async def content(payload: ContentRequest) -> StreamingResponse:
    """Stream content through an account-persistent loopback MEGAcmd WebDAV server."""
    lock = await account_lock(payload.account_key)
    await lock.acquire()
    session = payload.session.get_secret_value()
    home = account_home(payload.account_key)
    client: httpx.AsyncClient | None = None
    upstream: httpx.Response | None = None
    cleaned_up = False
    lock_released = False

    def release_lock() -> None:
        # The lock only serializes MEGAcmd command-server calls. Once the
        # capability URL is known, the transfer is plain HTTP to the loopback
        # WebDAV server, so the next range request may start immediately.
        # Browsers issue several small ranges while seeking; holding the lock
        # for whole transfers would queue them one behind another.
        nonlocal lock_released
        if lock_released:
            return
        lock_released = True
        lock.release()

    async def cleanup() -> None:
        nonlocal cleaned_up
        if cleaned_up:
            return
        cleaned_up = True
        try:
            if upstream is not None:
                await upstream.aclose()
        except (httpx.HTTPError, OSError, RuntimeError):
            LOGGER.warning("Closing the MEGA WebDAV response failed")
        finally:
            try:
                if client is not None:
                    release_content_client(home, client)
            except (httpx.HTTPError, OSError, RuntimeError):
                LOGGER.warning("Closing the MEGA WebDAV client failed")
            release_lock()

    try:
        if await ensure_authenticated(home, session, cached=True) is None:
            raise HTTPException(401, "The MEGA connection must be reconnected")

        # MEGAcmd persists one WebDAV server configuration per command server.
        # Once configured it ignores later port arguments and returns that
        # account's existing loopback endpoint instead, so a retry only helps
        # when the failure was transient; try a fresh port once before giving up.
        url = await configure_webdav(home, payload.path, session)

        headers: dict[str, str] = {"Accept-Encoding": "identity"}
        if payload.length is not None:
            end = payload.offset + payload.length - 1
            headers["Range"] = f"bytes={payload.offset}-{end}"
        elif payload.offset > 0:
            headers["Range"] = f"bytes={payload.offset}-"

        client = await borrow_content_client(home)
        for attempt in range(2):
            try:
                request = client.build_request("GET", url, headers=headers)
                upstream = await client.send(request, stream=True)
                if upstream.status_code not in {401, 403, 404, 410, 503}:
                    break
                await upstream.aclose()
            except httpx.TransportError:
                if attempt:
                    raise
            invalidate_account(home)
            if await ensure_authenticated(home, session) is None:
                raise HTTPException(401, "The MEGA connection must be reconnected")
            if attempt:
                raise HTTPException(502, "MEGA content is unavailable")
            url = await configure_webdav(home, payload.path, session)
        assert upstream is not None
        range_requested = "Range" in headers
        full_file_response = (
            range_requested
            and upstream.status_code == 200
            and payload.offset == 0
            and payload.length is not None
        )
        expected_status = 206 if range_requested else 200
        if upstream.status_code != expected_status and not full_file_response:
            raise HTTPException(502, "MEGA returned an invalid content response")

        content_range = upstream.headers.get("content-range", "")
        if payload.length is not None:
            content_length = upstream.headers.get("content-length")
            try:
                actual_length = (
                    int(content_length) if content_length is not None else None
                )
            except ValueError as exc:
                raise HTTPException(
                    502, "MEGA returned invalid content metadata"
                ) from exc
            expected_end = payload.offset + payload.length - 1
            range_metadata_valid = content_range.startswith(
                f"bytes {payload.offset}-{expected_end}/"
            )
            if actual_length != payload.length or (
                not full_file_response and not range_metadata_valid
            ):
                raise HTTPException(502, "MEGA returned invalid content metadata")
        elif payload.offset > 0 and not content_range.startswith(
            f"bytes {payload.offset}-"
        ):
            raise HTTPException(502, "MEGA returned invalid content metadata")

    except BaseException as exc:
        invalidate_account(home)
        await cleanup()
        if isinstance(exc, HTTPException):
            raise
        if isinstance(exc, httpx.TimeoutException):
            raise HTTPException(504, "MEGA content did not respond in time") from exc
        if isinstance(exc, httpx.HTTPError):
            raise HTTPException(502, "MEGA content is unavailable") from exc
        raise

    release_lock()

    async def body() -> AsyncIterator[bytes]:
        nonlocal upstream
        assert upstream is not None
        assert client is not None
        expected: int | None = None
        declared = upstream.headers.get("content-length")
        if declared is not None:
            try:
                expected = int(declared)
            except ValueError:
                expected = None
        sent = 0
        resumes = 0
        try:
            while True:
                failed = False
                try:
                    async for chunk in upstream.aiter_raw(
                        chunk_size=CONTENT_CHUNK_SIZE
                    ):
                        if not chunk:
                            continue
                        if expected is not None and sent + len(chunk) > expected:
                            chunk = chunk[: expected - sent]
                        if chunk:
                            sent += len(chunk)
                            yield chunk
                except httpx.HTTPError:
                    failed = True
                if expected is None or sent >= expected:
                    if failed:
                        # Do not let an exception containing the capability URL
                        # reach the server error logger.
                        LOGGER.warning("The MEGA WebDAV content stream failed")
                    break
                if resumes >= MAX_CONTENT_RESUMES:
                    LOGGER.warning(
                        "The MEGA WebDAV content stream stopped at %d of %d bytes",
                        sent,
                        expected,
                    )
                    break
                resumes += 1
                LOGGER.warning(
                    "The MEGA WebDAV content stream truncated at %d of %d bytes; "
                    "resuming (attempt %d)",
                    sent,
                    expected,
                    resumes,
                )
                try:
                    await upstream.aclose()
                except (httpx.HTTPError, OSError, RuntimeError):
                    pass
                resume_request = client.build_request(
                    "GET",
                    url,
                    headers={
                        "Accept-Encoding": "identity",
                        "Range": f"bytes={payload.offset + sent}-{payload.offset + expected - 1}",
                    },
                )
                try:
                    resumed = await client.send(resume_request, stream=True)
                except httpx.HTTPError:
                    LOGGER.warning("The MEGA WebDAV resume request failed")
                    break
                if (
                    resumed.status_code != 206
                    or resumed.headers.get("content-range", "").split("/")[0]
                    != f"bytes {payload.offset + sent}-{payload.offset + expected - 1}"
                    or resumed.headers.get("content-length") != str(expected - sent)
                ):
                    await resumed.aclose()
                    LOGGER.warning("The MEGA WebDAV resume request was refused")
                    break
                upstream = resumed
        finally:
            if expected is not None and sent < expected:
                invalidate_account(home)
            await cleanup()

    response_headers: dict[str, str] = {}
    for header in ("content-length", "accept-ranges"):
        value = upstream.headers.get(header)
        if value is not None:
            response_headers[header] = value
    return StreamingResponse(
        body(),
        media_type=upstream.headers.get("content-type", "application/octet-stream"),
        headers=response_headers,
    )


@app.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(payload: SessionRequest) -> Response:
    lock = await account_lock(payload.account_key)
    session = payload.session.get_secret_value()
    async with lock:
        home = account_home(payload.account_key)
        try:
            if await ensure_authenticated(home, session) is not None:
                result = await run_command("mega-logout", home=home, sensitive=(session,))
                if result.returncode != 0:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="MEGA logout failed. Retry disconnecting the account.",
                    )
        finally:
            await stop_server(home)
        pooled = _content_clients.get(home)
        if pooled is not None and pooled[1] == 0:
            del _content_clients[home]
            await pooled[0].aclose()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
