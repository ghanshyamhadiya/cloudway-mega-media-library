import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MediaPlayer } from "@/components/media-player";
import type { IndexedItem, PlaybackDescriptor } from "@/lib/api";

const item: IndexedItem = {
  id: "video-1",
  account_id: "account-1",
  account_display_name: "Main",
  provider: "mega",
  kind: "file",
  name: "Movie.mp4",
  path_display: "/Movie.mp4",
  parent_folder_id: null,
  mime_type: "video/mp4",
  extension: "mp4",
  size_bytes: 100,
  media_type: "video",
  provider_modified_at: null,
};
const nextItem = { ...item, id: "video-2", name: "Next.mp4" };
const diagnostic = {
  format_name: "mp4",
  duration_ms: 120_000,
  width: 1920,
  height: 1080,
  video_codec: "h264",
  audio_codec: "aac",
  bit_rate: 1_000_000,
  frame_rate: 24,
};
const nativeDescriptor: PlaybackDescriptor = {
  file_id: item.id,
  mode: "native",
  seekable: true,
  provisional: false,
  diagnostic,
  subtitles: [],
  progress: null,
};
const provisionalDescriptor: PlaybackDescriptor = {
  file_id: item.id,
  mode: "native",
  seekable: true,
  provisional: true,
  diagnostic: {
    format_name: null,
    duration_ms: null,
    width: null,
    height: null,
    video_codec: null,
    audio_codec: null,
    bit_rate: null,
    frame_rate: null,
  },
  subtitles: [],
  progress: null,
};

const apiMock = vi.hoisted(() => vi.fn());
// Cache calls go to their own mock so every test's strict apiMock stays strict
// about playback paths, while cache behaviour can be asserted on its own.
const cacheMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...original,
    // Arguments pass through untouched: tests assert exact call shapes.
    api: (...args: [string, RequestInit?]) => (args[0].includes("/cache") ? cacheMock(...args) : apiMock(...args)),
  };
});

function cacheStatus(overrides: Record<string, unknown> = {}) {
  return {
    file_id: "video-1",
    size_bytes: 1000,
    cached_bytes: 0,
    disk_bytes: 0,
    extents: [],
    pinned: false,
    filling: false,
    failed: false,
    stalled_on_space: false,
    throughput_bytes_per_second: null,
    ...overrides,
  };
}

function renderPlayer(overrides: Partial<React.ComponentProps<typeof MediaPlayer>> = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const props: React.ComponentProps<typeof MediaPlayer> = {
    item,
    state: "loading",
    attempt: 0,
    onStateChange: vi.fn(),
    onRetry: vi.fn(),
    onClose: vi.fn(),
    onNavigate: vi.fn(),
    ...overrides,
  };
  return {
    ...render(
      <QueryClientProvider client={queryClient}>
        <MediaPlayer {...props} />
      </QueryClientProvider>,
    ),
    props,
    queryClient,
  };
}

beforeEach(() => {
  cacheMock.mockReset();
  cacheMock.mockImplementation((path: string) =>
    Promise.resolve(path.endsWith("/release") ? undefined : cacheStatus()),
  );
  apiMock.mockReset();
  apiMock.mockImplementation((path: string) => {
    if (path.endsWith("/playback")) return Promise.resolve(nativeDescriptor);
    if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: nextItem });
    if (path.endsWith("/progress")) return Promise.resolve(undefined);
    throw new Error(`Unexpected API path: ${path}`);
  });
  Object.defineProperty(HTMLMediaElement.prototype, "play", {
    configurable: true,
    value: vi.fn(() => Promise.resolve()),
  });
  Object.defineProperty(HTMLMediaElement.prototype, "pause", {
    configurable: true,
    value: vi.fn(),
  });
  Object.defineProperty(document, "pictureInPictureEnabled", { configurable: true, value: false });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("MediaPlayer provisional descriptors", () => {
  const flush = () => act(async () => { await Promise.resolve(); });

  it("starts playback optimistically and keeps the same element when the probe lands", async () => {
    let landed = false;
    apiMock.mockImplementation((path: string) => {
      if (path.endsWith("/playback")) {
        return Promise.resolve(landed ? nativeDescriptor : provisionalDescriptor);
      }
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      return Promise.resolve(undefined);
    });
    vi.useFakeTimers();
    const { baseElement: container } = renderPlayer();
    await flush();
    await flush();
    const video = container.querySelector("video") as HTMLVideoElement;
    expect(video).toBeInTheDocument();
    expect(video.src).toContain("/files/video-1/stream?attempt=0");
    video.currentTime = 42;

    landed = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(4100); });
    await flush();

    const playbackCalls = apiMock.mock.calls.filter(([path]) => path.endsWith("/playback"));
    expect(playbackCalls.length).toBeGreaterThan(1);
    // Same mode: the running element must not be replaced or rewound.
    expect(container.querySelector("video")).toBe(video);
    expect(video.src).toContain("/files/video-1/stream?attempt=0");
    expect(video.currentTime).toBe(42);
    expect(screen.queryByText("Switched to live conversion for this format")).not.toBeInTheDocument();
  });

  it("switches source and shows a toast when the probe resolves to transcode", async () => {
    let landed = false;
    apiMock.mockImplementation((path: string) => {
      if (path.endsWith("/playback")) {
        return Promise.resolve(
          landed
            ? { ...nativeDescriptor, mode: "transcode" as const, seekable: false }
            : provisionalDescriptor,
        );
      }
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      return Promise.resolve(undefined);
    });
    vi.useFakeTimers();
    const { baseElement: container } = renderPlayer();
    await flush();
    await flush();
    const video = container.querySelector("video") as HTMLVideoElement;
    expect(video.src).toContain("/files/video-1/stream");

    landed = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(4100); });
    await flush();

    expect(video.src).toContain("/files/video-1/transcode");
    expect(screen.getByText("Switched to live conversion for this format")).toBeInTheDocument();
  });

  it("does not prompt to resume when a progress row arrives mid-playback", async () => {
    let landed = false;
    apiMock.mockImplementation((path: string) => {
      if (path.endsWith("/playback")) {
        return Promise.resolve(
          landed
            ? {
                ...nativeDescriptor,
                progress: {
                  position_ms: 42_000,
                  duration_ms: 120_000,
                  completed: false,
                  updated_at: "2026-01-01T00:00:00Z",
                },
              }
            : provisionalDescriptor,
        );
      }
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      return Promise.resolve(undefined);
    });
    vi.useFakeTimers();
    const { baseElement: container } = renderPlayer();
    await flush();
    await flush();
    const video = container.querySelector("video") as HTMLVideoElement;
    expect(video).toBeInTheDocument();
    fireEvent.playing(video);

    landed = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(4100); });
    await flush();

    expect(screen.queryByText("Continue watching?")).not.toBeInTheDocument();
    expect(container.querySelector("video")).toBe(video);
    expect(video.src).toContain("/files/video-1/stream?attempt=0");
  });

  it("does not show the error panel for a media error while provisional", async () => {
    apiMock.mockImplementation((path: string) => {
      if (path.endsWith("/playback")) return Promise.resolve(provisionalDescriptor);
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      return Promise.resolve(undefined);
    });
    const { baseElement: container } = renderPlayer();
    await waitFor(() => expect(container.querySelector("video")).toBeInTheDocument());
    const video = container.querySelector("video") as HTMLVideoElement;

    fireEvent.error(video);
    await flush();

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(container.querySelector(".player-buffering")).toBeInTheDocument();
    expect(apiMock).not.toHaveBeenCalledWith(expect.stringContaining("/stream/probe"));
  });
});

describe("MediaPlayer local cache", () => {
  it("registers as a viewer on open and releases, surviving tab close, on unmount", async () => {
    const { unmount } = renderPlayer();
    await waitFor(() => expect(cacheMock).toHaveBeenCalledWith("/files/video-1/cache/open", expect.objectContaining({ method: "POST" })));
    expect(cacheMock).not.toHaveBeenCalledWith("/files/video-1/cache/release", expect.anything());

    unmount();

    // keepalive is what lets the release reach the server when the tab closes.
    expect(cacheMock).toHaveBeenCalledWith("/files/video-1/cache/release", expect.objectContaining({ method: "POST", keepalive: true }));
    expect(cacheMock.mock.calls.filter(([path]) => path.endsWith("/open"))).toHaveLength(1);
  });

  it("keeps a file offline from settings and reports its saving progress", async () => {
    cacheMock.mockImplementation((path: string, init?: RequestInit) => {
      if (path.endsWith("/pin") && init?.method === "POST") return Promise.resolve(cacheStatus({ pinned: true, cached_bytes: 250 }));
      return Promise.resolve(path.endsWith("/release") ? undefined : cacheStatus());
    });
    renderPlayer();
    fireEvent.click(await screen.findByRole("button", { name: "Player settings" }));
    const toggle = await screen.findByRole("checkbox", { name: "Keep offline" });
    await waitFor(() => expect(toggle).toBeEnabled());
    expect(toggle).not.toBeChecked();
    expect(screen.getByText("Deleted when you close the player")).toBeInTheDocument();

    fireEvent.click(toggle);

    await waitFor(() => expect(toggle).toBeChecked());
    expect(cacheMock).toHaveBeenCalledWith("/files/video-1/cache/pin", expect.objectContaining({ method: "POST" }));
    expect(screen.getByText(/^Saving · /)).toBeInTheDocument();
  });
});

describe("MediaPlayer start plan", () => {
  // 120 MB over the descriptor's 120 s: playback consumes 1 MB/s.
  const film: IndexedItem = { ...item, size_bytes: 120_000_000 };

  function answerCache(overrides: Record<string, unknown>) {
    cacheMock.mockImplementation((path: string) =>
      Promise.resolve(path.endsWith("/release") ? undefined : cacheStatus({ size_bytes: film.size_bytes, ...overrides })),
    );
  }

  async function loadMetadata(container: HTMLElement) {
    const video = await waitFor(() => {
      const element = container.querySelector("video");
      expect(element).toBeInTheDocument();
      return element as HTMLVideoElement;
    });
    Object.defineProperty(video, "duration", { configurable: true, value: 120 });
    fireEvent.loadedMetadata(video);
    return video;
  }

  it("commits one seek on release and discards a cancelled drag", async () => {
    answerCache({ throughput_bytes_per_second: 10e6 });
    const { baseElement } = renderPlayer({ item: film });
    const video = await loadMetadata(baseElement);
    const slider = screen.getByRole("slider", { name: "Seek" });
    fireEvent.pointerDown(slider);
    fireEvent.change(slider, { target: { value: "12" } });
    fireEvent.change(slider, { target: { value: "50" } });
    expect(video.currentTime).toBe(0);
    fireEvent.pointerUp(slider);
    expect(video.currentTime).toBe(50);
    fireEvent.pointerDown(slider);
    fireEvent.change(slider, { target: { value: "80" } });
    fireEvent.pointerCancel(slider);
    expect(video.currentTime).toBe(50);
    fireEvent.change(slider, { target: { value: "60" } });
    expect(video.currentTime).toBe(60);
  });

  it("starts despite an unresponsive advisory cache endpoint", async () => {
    cacheMock.mockImplementation(() => new Promise(() => {}));
    const { baseElement } = renderPlayer({ item: film });
    await loadMetadata(baseElement);
    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
    expect(cacheMock.mock.calls.filter(([path]) => path.endsWith("/cache"))).toHaveLength(1);
  });

  it("plays straight away when the provider outpaces playback", async () => {
    answerCache({ throughput_bytes_per_second: 10e6 });
    const { baseElement } = renderPlayer({ item: film });
    await loadMetadata(baseElement);

    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
    expect(screen.queryByText("This video will pause to buffer")).not.toBeInTheDocument();
  });

  it("holds playback and offers an honest choice when the provider is too slow", async () => {
    // 0.25 MB/s against 1 MB/s of playback, planned at 85 % headroom.
    answerCache({ throughput_bytes_per_second: 0.25e6 });
    const { baseElement } = renderPlayer({ item: film });
    await loadMetadata(baseElement);

    expect(await screen.findByText("This video will pause to buffer")).toBeInTheDocument();
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();
    // (120e6 / 0.2125e6) − 120 + 6 ≈ 451 s.
    expect(screen.getByText(/wait about 8 min/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Wait for smooth playback" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Keep offline" })).toBeInTheDocument();
    // The filler is pointed at the start position while the viewer decides.
    await waitFor(() => expect(cacheMock).toHaveBeenCalledWith(
      "/files/video-1/cache/prefetch",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ offset: 0 }) }),
    ));
  });

  it("starts at once, knowingly, on Start now", async () => {
    answerCache({ throughput_bytes_per_second: 0.25e6 });
    const { baseElement } = renderPlayer({ item: film });
    await loadMetadata(baseElement);

    fireEvent.click(await screen.findByRole("button", { name: "Start now" }));

    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();
    expect(screen.queryByText("This video will pause to buffer")).not.toBeInTheDocument();
  });

  it("drops the hold if playback starts another way, such as the Space key", async () => {
    answerCache({ throughput_bytes_per_second: 0.25e6 });
    const { baseElement } = renderPlayer({ item: film });
    const video = await loadMetadata(baseElement);
    expect(await screen.findByText("This video will pause to buffer")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: " " });
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();
    fireEvent.playing(video);

    expect(screen.queryByText("This video will pause to buffer")).not.toBeInTheDocument();
  });

  it("begins by itself once the cache can sustain playback", async () => {
    answerCache({ throughput_bytes_per_second: 0.25e6 });
    const { baseElement } = renderPlayer({ item: film });
    await loadMetadata(baseElement);
    fireEvent.click(await screen.findByRole("button", { name: "Wait for smooth playback" }));
    expect(await screen.findByText("Buffering for smooth playback")).toBeInTheDocument();
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();

    // The filler has now cached everything: the next poll must release it.
    answerCache({ throughput_bytes_per_second: 0.25e6, extents: [[0, film.size_bytes]], cached_bytes: film.size_bytes });

    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled(), { timeout: 4_000 });
    expect(screen.queryByText("Buffering for smooth playback")).not.toBeInTheDocument();
  });

  it("says so, instead of counting down, when MEGA stops sending data", async () => {
    answerCache({ throughput_bytes_per_second: 0.25e6 });
    const { baseElement } = renderPlayer({ item: film });
    await loadMetadata(baseElement);
    fireEvent.click(await screen.findByRole("button", { name: "Wait for smooth playback" }));
    answerCache({ throughput_bytes_per_second: 0.25e6, failed: true });

    expect(await screen.findByRole("alert", {}, { timeout: 4_000 })).toHaveTextContent("MEGA has stopped sending data");
    expect(screen.queryByText(/ left · /)).not.toBeInTheDocument();
    cacheMock.mockClear();

    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    // Retrying points the filler back at the start position, which revives it.
    await waitFor(() => expect(cacheMock).toHaveBeenCalledWith("/files/video-1/cache/prefetch", expect.objectContaining({ method: "POST" })));
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();
  });

  it("keeps waiting when a poll brings no throughput figure", async () => {
    answerCache({ throughput_bytes_per_second: 0.25e6 });
    const { baseElement } = renderPlayer({ item: film });
    await loadMetadata(baseElement);
    fireEvent.click(await screen.findByRole("button", { name: "Wait for smooth playback" }));
    answerCache({ throughput_bytes_per_second: null });

    await act(() => new Promise((resolve) => setTimeout(resolve, 2_500)));

    // Unknown is not ready: starting now would only walk into a stall.
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();
    expect(screen.getByText("Buffering for smooth playback")).toBeInTheDocument();
  });

  it("marks the cached ranges on the timeline", async () => {
    answerCache({ throughput_bytes_per_second: 10e6, extents: [[0, 30_000_000], [60_000_000, 90_000_000]] });
    const { baseElement } = renderPlayer({ item: film });
    await loadMetadata(baseElement);

    await waitFor(() => expect(screen.getAllByTestId("cached-segment")).toHaveLength(2));
    const [first, second] = screen.getAllByTestId("cached-segment");
    expect(first).toHaveStyle({ left: "0%", width: "25%" });
    expect(second).toHaveStyle({ left: "50%", width: "25%" });
  });

  it("gives a measured estimate instead of a bare spinner while buffering", async () => {
    answerCache({ throughput_bytes_per_second: 10e6 });
    const { baseElement, queryClient } = renderPlayer({ item: film });
    const video = await loadMetadata(baseElement);
    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
    // The link then collapses mid-film.
    answerCache({ throughput_bytes_per_second: 0.25e6 });
    await act(async () => { await queryClient.refetchQueries({ queryKey: ["file-cache", "video-1"] }); });

    fireEvent.waiting(video);

    expect(await screen.findByText(/^Buffering · about .+ for smooth playback at /)).toBeInTheDocument();
  });
});

describe("MediaPlayer phases", () => {
  it("keeps advanced controls in settings and applies speed without replacing the video", async () => {
    const { baseElement, props } = renderPlayer();
    await screen.findByRole("button", { name: "Player settings" });
    const video = baseElement.querySelector("video")!;
    expect(screen.queryByRole("combobox", { name: "Playback speed" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Player settings" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Playback speed" }), { target: { value: "1.5" } });
    expect(video.playbackRate).toBe(1.5);
    expect(baseElement.querySelector("video")).toBe(video);
    fireEvent.keyDown(screen.getByRole("combobox", { name: "Playback speed" }), { key: "Escape" });
    expect(screen.queryByRole("region", { name: "Player settings" })).not.toBeInTheDocument();
    expect(props.onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByRole("slider", { name: "Seek" }), { key: "Escape" });
    expect(props.onClose).toHaveBeenCalled();
  });

  it("waits for the descriptor, then routes native playback and exposes neighbors", async () => {
    const { baseElement: container, props } = renderPlayer();
    expect(container.querySelector("video")).not.toBeInTheDocument();
    const video = await waitFor(() => {
      const element = container.querySelector("video");
      expect(element).toBeInTheDocument();
      return element as HTMLVideoElement;
    });
    expect(video.src).toContain("/files/video-1/stream?attempt=0");
    expect(video.poster).toContain("/files/video-1/thumbnail?size=large");
    fireEvent.click(screen.getByRole("button", { name: "Next: Next.mp4" }));
    await waitFor(() => expect(props.onNavigate).toHaveBeenCalledWith(nextItem));
  });

  it("uses transcode playback without seek, skip buttons, or keyboard seeking", async () => {
    apiMock.mockImplementation((path: string) => {
      if (path.endsWith("/playback")) return Promise.resolve({ ...nativeDescriptor, mode: "transcode", seekable: false });
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      return Promise.resolve(undefined);
    });
    const { baseElement: container } = renderPlayer();
    const video = await waitFor(() => {
      const element = container.querySelector("video");
      expect(element).toBeInTheDocument();
      return element as HTMLVideoElement;
    });
    expect(video.src).toContain("/files/video-1/transcode?attempt=0");
    expect(screen.getAllByText("Live conversion · Not seekable")).toHaveLength(2);
    expect(screen.queryByRole("slider", { name: "Seek" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Back 10 seconds" })).not.toBeInTheDocument();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(video.currentTime).toBe(0);
    expect(apiMock).not.toHaveBeenCalledWith(expect.stringContaining("/progress"), expect.anything());
  });

  it("prompts for native resume, starts after metadata, and saves on close", async () => {
    apiMock.mockImplementation((path: string) => {
      if (path.endsWith("/playback")) return Promise.resolve({
        ...nativeDescriptor,
        progress: { position_ms: 42_000, duration_ms: 120_000, completed: false, updated_at: "2026-01-01T00:00:00Z" },
      });
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      if (path.endsWith("/progress")) return Promise.resolve(undefined);
      throw new Error(path);
    });
    const { baseElement: container, props } = renderPlayer();
    const resume = await screen.findByRole("button", { name: "Resume at 0:42" });
    const video = container.querySelector("video") as HTMLVideoElement;
    fireEvent.click(resume);
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();
    Object.defineProperty(video, "duration", { configurable: true, value: 120 });
    fireEvent.loadedMetadata(video);
    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
    expect(video.currentTime).toBe(42);
    fireEvent.timeUpdate(video, { target: { currentTime: 51 } });
    fireEvent.playing(video);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/files/video-1/progress", expect.objectContaining({ method: "PUT" })));
    await waitFor(() => expect(props.onClose).toHaveBeenCalled());
    const progressCall = apiMock.mock.calls.find(([path]) => path.endsWith("/progress"));
    expect(JSON.parse(progressCall?.[1].body)).toMatchObject({ position_ms: 51_000, duration_ms: 120_000, completed: false });
  });

  it("keeps the resume prompt when metadata loads before the user chooses", async () => {
    apiMock.mockImplementation((path: string) => {
      if (path.endsWith("/playback")) return Promise.resolve({
        ...nativeDescriptor,
        progress: { position_ms: 42_000, duration_ms: 120_000, completed: false, updated_at: "2026-01-01T00:00:00Z" },
      });
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      if (path.endsWith("/progress")) return Promise.resolve(undefined);
      throw new Error(path);
    });
    const { baseElement: container } = renderPlayer();
    // preload="metadata" lets the browser load metadata on its own, before the
    // user answers the prompt. The prompt must not disappear under them.
    const video = await waitFor(() => {
      const element = container.querySelector("video");
      expect(element).toBeInTheDocument();
      return element as HTMLVideoElement;
    });
    Object.defineProperty(video, "duration", { configurable: true, value: 120 });
    fireEvent.loadedMetadata(video);
    const resume = await screen.findByRole("button", { name: "Resume at 0:42" });
    fireEvent.click(resume);
    await waitFor(() => expect(HTMLMediaElement.prototype.play).toHaveBeenCalled());
    expect(video.currentTime).toBe(42);
  });

  it("returns playback to the full player when bringing PiP back", async () => {
    Object.defineProperty(document, "pictureInPictureEnabled", { configurable: true, value: true });
    const requestFullscreen = vi.fn(() => Promise.resolve());
    Object.defineProperty(HTMLElement.prototype, "requestFullscreen", {
      configurable: true,
      value: requestFullscreen,
    });
    const exitPictureInPicture = vi.fn(async () => {
      const media = document.pictureInPictureElement as HTMLVideoElement | null;
      Object.defineProperty(document, "pictureInPictureElement", { configurable: true, value: null });
      media?.dispatchEvent(new Event("leavepictureinpicture"));
    });
    Object.defineProperty(document, "exitPictureInPicture", { configurable: true, value: exitPictureInPicture });
    Object.defineProperty(HTMLVideoElement.prototype, "requestPictureInPicture", {
      configurable: true,
      value: vi.fn(async function (this: HTMLVideoElement) {
        Object.defineProperty(document, "pictureInPictureElement", { configurable: true, value: this });
        this.dispatchEvent(new Event("enterpictureinpicture"));
        return {} as PictureInPictureWindow;
      }),
    });
    renderPlayer();
    fireEvent.click(await screen.findByRole("button", { name: "Play in popup" }));
    expect(screen.getByRole("dialog")).toHaveAttribute("aria-modal", "false");
    fireEvent.click(await screen.findByRole("button", { name: "Bring it back" }));
    await waitFor(() => expect(exitPictureInPicture).toHaveBeenCalled());
    // Leaving the popup hands playback back to the window, and must not force
    // fullscreen: that is now an explicit choice.
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Bring it back" })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "Play in popup" })).toBeInTheDocument();
    expect(requestFullscreen).not.toHaveBeenCalled();
  });

  it("loads selectable text subtitles with credentials and revokes blob URLs", async () => {
    const createObjectURL = vi.fn(() => "blob:captions");
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createObjectURL });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revokeObjectURL });
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("WEBVTT", { status: 200 }));
    apiMock.mockImplementation((path: string) => {
      if (path.endsWith("/playback")) return Promise.resolve({
        ...nativeDescriptor,
        subtitles: [
          { track_key: "eng", source: "embedded", language: "en", label: "English", codec: "webvtt", text_based: true, available: true },
          { track_key: "pgs", source: "embedded", language: null, label: "Image captions", codec: "pgs", text_based: false, available: false },
        ],
      });
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      return Promise.resolve(undefined);
    });
    const { baseElement: container, unmount } = renderPlayer();
    fireEvent.click(await screen.findByRole("button", { name: "Player settings" }));
    expect(await screen.findByRole("option", { name: "English" })).toBeInTheDocument();
    expect(await screen.findByRole("combobox", { name: "Subtitles" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "English" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Image captions" })).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/subtitles/eng"), expect.objectContaining({ credentials: "include", signal: expect.any(AbortSignal) }));
    expect(container.querySelector("track")).toHaveAttribute("src", "blob:captions");
    unmount();
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:captions");
  });

  it("hides controls while timeupdate keeps advancing, and resets on activity", async () => {
    const { baseElement: container } = renderPlayer({ state: "ready" });
    const video = await waitFor(() => {
      expect(container.querySelector("video")).toBeInTheDocument();
      return container.querySelector("video")!;
    });
    vi.useFakeTimers();
    fireEvent.playing(video);
    for (let i = 1; i <= 16; i++) {
      await act(async () => {
        fireEvent.timeUpdate(video, { target: { currentTime: i / 4 } });
        vi.advanceTimersByTime(250);
      });
    }
    expect(container.querySelector(".player-video")).toHaveClass("player-immersive");
    fireEvent.pointerMove(container.querySelector(".player-video")!);
    expect(container.querySelector(".player-video")).not.toHaveClass("player-immersive");
    await act(async () => { vi.advanceTimersByTime(2000); });
    fireEvent.pointerMove(container.querySelector(".player-video")!);
    await act(async () => { vi.advanceTimersByTime(2000); });
    expect(container.querySelector(".player-video")).not.toHaveClass("player-immersive");
  });

  it("closes and navigates even if a progress save never resolves", async () => {
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) => path.endsWith("/progress") ? new Promise(() => {}) : fallback(path));
    const { baseElement: container, props } = renderPlayer({ state: "ready" });
    await waitFor(() => expect(container.querySelector("video")).toBeInTheDocument());
    fireEvent.playing(container.querySelector("video")!);
    fireEvent.timeUpdate(container.querySelector("video")!, { target: { currentTime: 42 } });
    fireEvent.click(screen.getByRole("button", { name: "Next: Next.mp4" }));
    expect(props.onNavigate).toHaveBeenCalledWith(nextItem);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(props.onClose).toHaveBeenCalled();
    expect(JSON.parse(apiMock.mock.calls.find(([path]) => path.endsWith("/progress"))?.[1].body)).toMatchObject({ position_ms: 42000 });
  });

  it("keeps available subtitles when another track fails", async () => {
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:good") });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
      new Response("WEBVTT", { status: String(url).endsWith("/good") ? 200 : 404 }));
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) => path.endsWith("/playback") ? Promise.resolve({
      ...nativeDescriptor,
      subtitles: ["good", "bad"].map((key) => ({ track_key: key, source: "sidecar", language: "en", label: key, codec: "webvtt", text_based: true, available: true })),
    }) : fallback(path));
    renderPlayer();
    fireEvent.click(await screen.findByRole("button", { name: "Player settings" }));
    expect(await screen.findByRole("option", { name: "good" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "bad" })).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Some subtitles could not be loaded");
  });

  it("does not create a blob URL if subtitle loading finishes after close", async () => {
    const create = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: create });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    let finish!: (response: Response) => void;
    const fetchMock = vi.spyOn(globalThis, "fetch").mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) => path.endsWith("/playback") ? Promise.resolve({
      ...nativeDescriptor, subtitles: [{ track_key: "late", label: "Late", text_based: true, available: true }],
    }) : fallback(path));
    const { unmount } = renderPlayer();
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    unmount();
    expect((fetchMock.mock.calls[0]?.[1]?.signal as AbortSignal).aborted).toBe(true);
    await act(async () => { finish(new Response("WEBVTT")); });
    expect(create).not.toHaveBeenCalled();
  });

  it("fits the player inside a 320 pixel viewport", async () => {
    const original = window.innerWidth;
    Object.defineProperty(window, "innerWidth", { configurable: true, value: 320 });
    try {
      const { baseElement: container } = renderPlayer();
      const card = container.querySelector(".player-theater") as HTMLElement;
      expect(card.style.width).toBe("");
      expect(screen.getByRole("dialog")).toHaveAttribute("aria-modal", "true");
      expect(screen.queryByRole("button", { name: "Resize player" })).not.toBeInTheDocument();
      await waitFor(() => expect(container.querySelector("video")).toBeInTheDocument());
    } finally { Object.defineProperty(window, "innerWidth", { configurable: true, value: original }); }
  });

  it("reports a failed progress save without blocking playback", async () => {
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) => path.endsWith("/progress") ? Promise.reject(new Error("offline")) : fallback(path));
    const { baseElement: container } = renderPlayer({ state: "ready" });
    await waitFor(() => expect(container.querySelector("video")).toBeInTheDocument());
    fireEvent.playing(container.querySelector("video")!);
    fireEvent.pause(container.querySelector("video")!);
    expect(await screen.findByRole("status")).toHaveTextContent("Watch progress could not be saved");
    expect(container.querySelector("video")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close" })).toBeEnabled();
  });
});
