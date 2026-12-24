"""Run with python -m tests.playback_smoke against a local production web build.

Use a temporary database and cache, a silent FFmpeg test pattern, and a delayed
provider. No MEGA session or user media is read. Browser dependencies live in CI.
"""

import asyncio
import os
import secrets
import subprocess
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import imageio_ffmpeg
import uvicorn
from playwright.async_api import async_playwright


async def exercise(directory: Path, clip: bytes) -> None:
    os.environ.update(
        APP_ENV="test",
        DATABASE_URL=f"sqlite+aiosqlite:///{directory / 'smoke.db'}",
        MEDIA_CACHE_DIR=str(directory / "media"),
        MEDIA_CACHE_ENABLED="true",
        APP_SECRET_KEY=secrets.token_urlsafe(48),
        COOKIE_SECURE="false",
        CORS_ORIGINS='["http://127.0.0.1:3000"]',
    )
    from app.api.deps import get_mega_provider
    from app.db.base import Base
    from app.db.session import engine, get_db
    from app.main import app
    from app.providers.base import ProviderMediaInfo
    from tests.test_cloud_accounts import APP_PASSWORD
    from tests.test_files import ReadProvider

    class VideoProvider(ReadProvider):
        async def probe_media(self, *args: str) -> ProviderMediaInfo:
            return ProviderMediaInfo("webm", 16000, 320, 180, "vp8", None, None, 24, ())

        @asynccontextmanager
        async def content_stream(
            self,
            session: str,
            account_key: str,
            path: str,
            offset: int = 0,
            length: int | None = None,
        ) -> AsyncIterator[AsyncIterator[bytes]]:
            self.stream_calls.append((offset, length))

            async def chunks() -> AsyncIterator[bytes]:
                await asyncio.sleep(0.25)
                data = clip[offset : offset + length if length is not None else None]
                for index in range(0, len(data), 65536):
                    await asyncio.sleep(0.04)
                    yield data[index : index + 65536]

            yield chunks()

    provider = VideoProvider()
    provider.tree["/Media"] = [
        replace(
            provider.tree["/Media"][0],
            name="Sample.webm",
            path="/Media/Sample.webm",
            size_bytes=len(clip),
            mime_type="video/webm",
        )
    ]
    # The shared unit-test helpers install an in-memory DB override at import.
    # Use the same temporary file DB for HTTP requests and background probes.
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides[get_mega_provider] = lambda: provider
    assert engine.url.database == str(directory / "smoke.db")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8000, access_log=False))
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                raise RuntimeError("API startup failed")
            await asyncio.sleep(0.05)
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome")
            page = await browser.new_page()
            api = page.request
            base = "http://127.0.0.1:8000/api/v1"
            registration = await api.post(
                f"{base}/auth/register",
                data={
                    "email": "player@example.test",
                    "password": APP_PASSWORD,
                    "display_name": "Viewer",
                },
            )
            assert registration.ok, registration.status
            csrf = next(
                c["value"] for c in await page.context.cookies() if c["name"] == "multi_csrf"
            )
            headers = {"X-CSRF-Token": csrf}
            account = await api.post(
                f"{base}/cloud-accounts/mega/connect",
                headers=headers,
                data={"display_name": "Fixture"},
            )
            assert account.ok, account.status
            account_id = (await account.json())["id"]
            sync = await api.post(f"{base}/cloud-accounts/{account_id}/sync", headers=headers)
            assert sync.ok, sync.status
            await page.goto("http://127.0.0.1:3000/library")
            play = page.get_by_role("button", name="Play Sample.webm").first
            await play.wait_for()
            await page.evaluate("""() => {
              window.stats = { stalls: 0 };
              document.addEventListener('click', () => stats.start = performance.now(),
                {once: true, capture: true});
              document.addEventListener('playing', e => {
                if (e.target.tagName !== 'VIDEO' || stats.first) return;
                e.target.requestVideoFrameCallback(t => stats.first = t - stats.start);
              }, true);
              document.addEventListener('waiting', e => {
                if (e.target.tagName === 'VIDEO' && stats.first && !e.target.seeking)
                  stats.stalls++;
              }, true);
            }""")
            await play.click()
            await page.wait_for_function(
                "stats.first > 0 && document.querySelector('video')?.currentTime > 2"
            )
            await page.wait_for_function(
                """async () => {
              const r = await fetch('http://127.0.0.1:8000/api/v1/cache', {credentials: 'include'});
              return (await r.json()).entries.some(e => e.cached_bytes === e.size_bytes);
            }""",
                polling=200,
            )
            calls = len(provider.stream_calls)
            # Chrome can satisfy a seek from its own buffer. Issue an independent
            # authenticated range to verify that the API also hits disk.
            snapshot = await api.get(f"{base}/cache")
            file_id = (await snapshot.json())["entries"][0]["file_id"]
            mid = len(clip) // 2
            sample = await api.get(
                f"{base}/files/{file_id}/stream",
                headers={"Range": f"bytes={mid}-{mid + 65535}"},
            )
            assert sample.status == 206 and sample.headers["x-cloudway-cache"] == "hit"
            assert await sample.body() == clip[mid : mid + 65536]
            for target in (10, 3):
                await page.evaluate(
                    """target => {
                  const video = document.querySelector('video');
                  const start = performance.now();
                  stats.seek = null;
                  video.addEventListener('seeked', () =>
                    video.requestVideoFrameCallback((t, frame) => {
                    if (Math.abs(frame.mediaTime - target) < 1) stats.seek = t - start;
                  }), {once:true});
                  video.currentTime = target;
                }""",
                    target,
                )
                await page.wait_for_function("stats.seek !== null")
                print(
                    "Warm seek to",
                    target,
                    "seconds, decoded frame ms:",
                    await page.evaluate("stats.seek"),
                )
            print("Cold start to decoded frame ms:", await page.evaluate("stats.first"))
            print("Unplanned waits:", await page.evaluate("stats.stalls"))
            print("Provider requests:", provider.stream_calls)
            assert len(provider.stream_calls) == calls, "warm seek reopened the provider"
            assert calls == 1, "opening the clip should need only one provider request"
            await browser.close()
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        directory = Path(root)
        sample = directory / "sample.webm"
        subprocess.run(  # noqa: S603
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=24",
                "-t",
                "16",
                "-an",
                "-c:v",
                "libvpx",
                "-deadline",
                "realtime",
                "-g",
                "24",
                "-b:v",
                "400k",
                str(sample),
            ],
            check=True,
        )
        asyncio.run(exercise(directory, sample.read_bytes()))
