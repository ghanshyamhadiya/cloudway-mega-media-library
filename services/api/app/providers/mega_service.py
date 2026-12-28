import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime

import httpx

from app.providers.base import (
    ConnectedIdentity,
    ConnectionHealth,
    ProviderAuthenticationError,
    ProviderCapabilities,
    ProviderError,
    ProviderImage,
    ProviderItem,
    ProviderMediaInfo,
    ProviderRateLimitError,
    ProviderSessionError,
    ProviderSubtitle,
    ProviderSubtitleTrack,
    ProviderTimeoutError,
    ProviderTranscodeUnavailableError,
    ProviderUnavailableError,
    ProviderUnsupportedMediaError,
)

ALLOWED_IMAGE_TYPES = frozenset({"image/webp", "image/jpeg", "image/png", "image/gif"})
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_SUBTITLE_BYTES = 10 * 1024 * 1024
_service_providers: dict[tuple[str, float], "MegaServiceProvider"] = {}


def get_service_provider(base_url: str, timeout_seconds: float) -> "MegaServiceProvider":
    key = (base_url, timeout_seconds)
    if key not in _service_providers:
        _service_providers[key] = MegaServiceProvider(
            base_url, timeout_seconds, shared_streaming=True
        )
    return _service_providers[key]


async def close_service_providers() -> None:
    providers = list(_service_providers.values())
    _service_providers.clear()
    for provider in providers:
        await provider.aclose()


class MegaServiceProvider:
    """Adapter for the containerized MEGAcmd bridge (services/mega).

    Passwords and session tokens are only ever placed in JSON request bodies,
    never in URLs, query strings, or log records.
    """

    provider = "mega"
    capabilities = ProviderCapabilities(
        check_connection=True,
        disconnect=True,
        list_root=True,
        list_folder=True,
        download=True,
        streaming=True,
    )

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        shared_streaming: bool = False,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._transport = transport
        self._shared_streaming = shared_streaming
        self._stream_clients: dict[str, tuple[httpx.AsyncClient, int]] = {}

    async def _acquire_stream_client(self, account_key: str) -> httpx.AsyncClient:
        if not self._shared_streaming:
            return self._client()
        existing = self._stream_clients.get(account_key)
        if existing is not None:
            client, users = existing
            self._stream_clients[account_key] = (client, users + 1)
            return client
        retired = None
        if len(self._stream_clients) >= 128:
            idle = next(
                (key for key, (_, users) in self._stream_clients.items() if not users), None
            )
            if idle is None:
                raise ProviderUnavailableError
            retired, _users = self._stream_clients.pop(idle)
        if retired is not None:
            await retired.aclose()
            return await self._acquire_stream_client(account_key)
        client = self._client()
        self._stream_clients[account_key] = (client, 1)
        return client

    async def _release_stream_client(self, account_key: str, client: httpx.AsyncClient) -> None:
        if not self._shared_streaming:
            await client.aclose()
            return
        existing = self._stream_clients.get(account_key)
        if existing is not None and existing[0] is client:
            self._stream_clients[account_key] = (client, max(0, existing[1] - 1))

    async def aclose(self) -> None:
        clients = list(self._stream_clients.values())
        self._stream_clients.clear()
        for client, _users in clients:
            await client.aclose()

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(self._timeout),
            transport=self._transport,
            limits=httpx.Limits(
                max_connections=16, max_keepalive_connections=4, keepalive_expiry=30.0
            ),
        )

    async def _post(self, path: str, payload: dict[str, str]) -> httpx.Response:
        try:
            async with self._client() as client:
                response = await client.post(path, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError from exc

        if response.status_code == httpx.codes.UNAUTHORIZED:
            raise ProviderAuthenticationError
        if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
            raise ProviderRateLimitError
        if response.status_code == httpx.codes.GATEWAY_TIMEOUT:
            raise ProviderTimeoutError
        if response.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
            raise ProviderUnavailableError
        if response.status_code >= httpx.codes.BAD_REQUEST:
            raise ProviderError
        return response

    async def connect_with_password(
        self, email: str, password: str, account_key: str
    ) -> ConnectedIdentity:
        response = await self._post(
            "/connect",
            {"account_key": account_key, "email": email, "password": password},
        )
        try:
            body = response.json()
            provider_account_id = str(body["provider_account_id"]).strip().lower()
            session = str(body["session"]).strip()
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderUnavailableError from exc
        if not provider_account_id or not session:
            raise ProviderAuthenticationError
        return ConnectedIdentity(provider_account_id=provider_account_id, session=session)

    async def import_current_session(self, account_key: str) -> ConnectedIdentity:
        del account_key
        raise ProviderUnavailableError

    async def check_connection(self, session: str, account_key: str) -> ConnectionHealth:
        response = await self._post("/check", {"account_key": account_key, "session": session})
        try:
            healthy = bool(response.json()["healthy"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderUnavailableError from exc
        if not healthy:
            raise ProviderSessionError
        return ConnectionHealth(healthy=True)

    async def disconnect(self, session: str, account_key: str) -> None:
        await self._post("/logout", {"account_key": account_key, "session": session})
        pooled = self._stream_clients.get(account_key)
        if pooled is not None and pooled[1] == 0:
            del self._stream_clients[account_key]
            await pooled[0].aclose()

    async def list_root(self, session: str, account_key: str) -> list[ProviderItem]:
        return await self.list_folder(session, account_key, "/")

    async def list_folder(self, session: str, account_key: str, path: str) -> list[ProviderItem]:
        response = await self._post(
            "/list", {"account_key": account_key, "session": session, "path": path}
        )
        try:
            body = response.json()
            if not isinstance(body, list):
                raise TypeError
            items: list[ProviderItem] = []
            for raw in body:
                if not isinstance(raw, dict):
                    raise TypeError
                provider_id = str(raw["provider_id"])
                name = str(raw["name"])
                item_path = str(raw["path"])
                parent_path = raw.get("parent_path")
                size = raw.get("size_bytes")
                modified = raw.get("modified_at")
                mime = raw.get("mime_type")
                if not provider_id or not name or not item_path.startswith("/"):
                    raise ValueError
                if parent_path is not None and not isinstance(parent_path, str):
                    raise TypeError
                if size is not None and (not isinstance(size, int) or size < 0):
                    raise ValueError
                items.append(
                    ProviderItem(
                        provider_id=provider_id,
                        name=name,
                        path=item_path,
                        parent_path=parent_path,
                        is_folder=bool(raw["is_folder"]),
                        size_bytes=size,
                        modified_at=(
                            datetime.fromisoformat(str(modified).replace("Z", "+00:00"))
                            if modified is not None
                            else None
                        ),
                        mime_type=str(mime) if mime is not None else None,
                    )
                )
            return items
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderUnavailableError from exc

    async def fetch_image(
        self, session: str, account_key: str, path: str, prefer_preview: bool = False
    ) -> ProviderImage | None:
        """Returns MEGA's own stored thumbnail/preview, or None when it has none."""
        try:
            async with self._client() as client:
                response = await client.post(
                    "/thumbnail",
                    json={
                        "account_key": account_key,
                        "session": session,
                        "path": path,
                        "prefer_preview": prefer_preview,
                    },
                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError from exc

        if response.status_code == httpx.codes.NOT_FOUND:
            return None
        if response.status_code == httpx.codes.UNAUTHORIZED:
            raise ProviderSessionError
        if response.status_code == httpx.codes.GATEWAY_TIMEOUT:
            raise ProviderTimeoutError
        if response.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
            raise ProviderUnavailableError
        if response.status_code >= httpx.codes.BAD_REQUEST:
            raise ProviderError

        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        data = response.content
        if content_type not in ALLOWED_IMAGE_TYPES or not data or len(data) > MAX_IMAGE_BYTES:
            return None
        return ProviderImage(data=data, content_type=content_type)

    async def probe_media(self, session: str, account_key: str, path: str) -> ProviderMediaInfo:
        response = await self._post(
            "/probe", {"account_key": account_key, "session": session, "path": path}
        )
        try:
            body = response.json()
            if not isinstance(body, dict):
                raise TypeError
            raw_tracks = body.get("subtitle_tracks", [])
            if not isinstance(raw_tracks, list):
                raise TypeError
            tracks = tuple(
                ProviderSubtitleTrack(
                    index=int(track["index"]),
                    codec=str(track["codec"]),
                    language=str(track["language"]) if track.get("language") else None,
                    label=str(track["label"]) if track.get("label") else None,
                    text_based=bool(track["text_based"]),
                )
                for track in raw_tracks
                if isinstance(track, dict)
            )
            return ProviderMediaInfo(
                format_name=str(body["format_name"]) if body.get("format_name") else None,
                duration_ms=int(body["duration_ms"])
                if body.get("duration_ms") is not None
                else None,
                width=int(body["width"]) if body.get("width") is not None else None,
                height=int(body["height"]) if body.get("height") is not None else None,
                video_codec=str(body["video_codec"]) if body.get("video_codec") else None,
                audio_codec=str(body["audio_codec"]) if body.get("audio_codec") else None,
                bit_rate=int(body["bit_rate"]) if body.get("bit_rate") is not None else None,
                frame_rate=float(body["frame_rate"])
                if body.get("frame_rate") is not None
                else None,
                subtitle_tracks=tracks,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderUnavailableError from exc

    @asynccontextmanager
    async def transcode_stream(
        self,
        session: str,
        account_key: str,
        path: str,
        operation_id: str,
    ) -> AsyncIterator[AsyncIterator[bytes]]:
        client = self._client()
        try:
            request = client.build_request(
                "POST",
                "/transcode",
                json={
                    "account_key": account_key,
                    "session": session,
                    "path": path,
                    "operation_id": operation_id,
                },
            )
            response = await client.send(request, stream=True)
            if response.status_code == httpx.codes.UNAUTHORIZED:
                raise ProviderSessionError
            if response.status_code == httpx.codes.UNSUPPORTED_MEDIA_TYPE:
                raise ProviderUnsupportedMediaError
            if response.status_code == httpx.codes.GATEWAY_TIMEOUT:
                raise ProviderTimeoutError
            if response.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
                raise ProviderTranscodeUnavailableError
            if response.status_code >= httpx.codes.BAD_REQUEST:
                raise ProviderError
            yield response.aiter_bytes(chunk_size=64 * 1024)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError from exc
        finally:
            if "response" in locals():
                await response.aclose()
            # StreamingResponse cancellation can cancel this generator while the
            # downstream socket is closing. Run cleanup in its own task/client so
            # that cancellation cannot strand a CPU-heavy FFmpeg process.
            asyncio.create_task(self._cancel_transcode_safely(session, account_key, operation_id))
            await client.aclose()

    async def _cancel_transcode_safely(
        self, session: str, account_key: str, operation_id: str
    ) -> None:
        try:
            await self.cancel_transcode(session, account_key, operation_id)
        except ProviderError:
            pass

    async def cancel_transcode(self, session: str, account_key: str, operation_id: str) -> None:
        try:
            async with self._client() as client:
                response = await client.post(
                    "/media-cancel",
                    json={
                        "account_key": account_key,
                        "session": session,
                        "operation_id": operation_id,
                    },
                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError from exc
        if response.status_code == httpx.codes.NOT_FOUND:
            return
        if response.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
            raise ProviderUnavailableError
        if response.status_code >= httpx.codes.BAD_REQUEST:
            raise ProviderError

    async def extract_subtitle(
        self,
        session: str,
        account_key: str,
        path: str,
        *,
        stream_index: int | None = None,
    ) -> ProviderSubtitle:
        payload: dict[str, str | int] = {
            "account_key": account_key,
            "session": session,
            "path": path,
        }
        if stream_index is not None:
            payload["stream_index"] = stream_index
        try:
            async with self._client() as client:
                response = await client.post("/subtitle", json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError from exc
        if response.status_code == httpx.codes.UNAUTHORIZED:
            raise ProviderSessionError
        if response.status_code == httpx.codes.NOT_FOUND:
            raise ProviderUnsupportedMediaError
        if response.status_code == httpx.codes.UNSUPPORTED_MEDIA_TYPE:
            raise ProviderUnsupportedMediaError
        if response.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
            raise ProviderUnavailableError
        if response.status_code >= httpx.codes.BAD_REQUEST:
            raise ProviderError
        data = response.content
        if not data or len(data) > MAX_SUBTITLE_BYTES:
            raise ProviderUnsupportedMediaError
        return ProviderSubtitle(data=data)

    @asynccontextmanager
    async def content_stream(
        self,
        session: str,
        account_key: str,
        path: str,
        offset: int = 0,
        length: int | None = None,
    ) -> AsyncIterator[AsyncIterator[bytes]]:
        client = await self._acquire_stream_client(account_key)
        payload: dict[str, str | int] = {
            "account_key": account_key,
            "session": session,
            "path": path,
            "offset": offset,
        }
        if length is not None:
            payload["length"] = length
        try:
            request = client.build_request("POST", "/content", json=payload)
            response = await client.send(request, stream=True)
            if response.status_code == httpx.codes.UNAUTHORIZED:
                raise ProviderSessionError
            if response.status_code == httpx.codes.GATEWAY_TIMEOUT:
                raise ProviderTimeoutError
            if response.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
                raise ProviderUnavailableError
            if response.status_code >= httpx.codes.BAD_REQUEST:
                raise ProviderError
            yield response.aiter_bytes(chunk_size=256 * 1024)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError from exc
        finally:
            try:
                if "response" in locals():
                    await response.aclose()
            finally:
                await self._release_stream_client(account_key, client)
