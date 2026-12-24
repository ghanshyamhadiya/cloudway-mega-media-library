"""Measure /playback through first validated range using the HTTP test provider."""

import statistics
import time

from tests.test_media_cache_routes import cache as cache
from tests.test_media_cache_routes import eventually, files_api, video
from tests.test_media_cache_routes import provider as provider


async def test_latency(client, provider, cache, monkeypatch):
    provider.source = b"\x00\x00\x00\x20ftypisom" + provider.source[12:]
    monkeypatch.setattr(files_api, "schedule_background_probe", lambda *_: None)
    csrf, video_id = await video(client)
    url = f"/api/v1/files/{video_id}"
    headers = {"X-CSRF-Token": csrf}
    provider.first_chunk_delay = 0.25
    cold, warm, calls = [], [], []
    for _ in range(7):
        provider.stream_calls.clear()
        await client.post(url + "/cache/open", headers=headers)
        start = time.perf_counter()
        assert (await client.get(url + "/playback")).json()["provisional"]
        for timings in (cold, warm):
            r = await client.get(url + "/stream", headers={"Range": "bytes=0-11"})
            assert r.status_code == 206 and r.content == provider.source[:12]
            timings.append(round(1000 * (time.perf_counter() - start), 1))
            start = time.perf_counter()
        calls.append(len(provider.stream_calls))
        assert (await client.post(url + "/cache/release", headers=headers)).status_code == 204
    print(
        "median ms cold",
        statistics.median(cold),
        cold,
        "warm",
        statistics.median(warm),
        warm,
        "requests",
        calls,
    )


async def test_seek(client, provider, cache):
    csrf, video_id = await video(client)
    url = f"/api/v1/files/{video_id}"
    headers = {"X-CSRF-Token": csrf}
    timings = []
    for _ in range(7):
        provider.stream_calls.clear()
        provider.first_chunk_delay = 0.5
        await client.post(url + "/cache/prefetch", json={"offset": 0}, headers=headers)
        await eventually(lambda: bool(provider.stream_calls))
        provider.first_chunk_delay = 0.1
        start = time.perf_counter()
        r = await client.get(url + "/stream", headers={"Range": "bytes=4200-4211"})
        assert r.content == provider.source[4200:4212]
        timings.append(round(1000 * (time.perf_counter() - start), 1))
        assert (await client.post(url + "/cache/release", headers=headers)).status_code == 204
    print("median ms seek", statistics.median(timings), timings)
