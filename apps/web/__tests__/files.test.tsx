import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { PlayerHostProvider } from "@/components/player-host";
import { beforeEach, describe, expect, it, vi } from "vitest";
import FilesPage from "@/app/(app)/files/page";

const account = {
  id: "account-1",
  provider: "mega",
  display_name: "MEGA Main",
  provider_account_id: "main@example.test",
  status: "connected",
  enabled: true,
  last_checked_at: null,
  last_error_code: null,
  last_error_message: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  capabilities: {
    check_connection: true,
    disconnect: true,
    list_root: true,
    download: true,
    streaming: true,
  },
};
const archiveAccount = {
  ...account,
  id: "account-2",
  display_name: "MEGA Archive",
  provider_account_id: "archive@example.test",
};

const folder = {
  id: "folder-1",
  account_id: account.id,
  account_display_name: account.display_name,
  provider: account.provider,
  kind: "folder",
  name: "Media",
  path_display: "/Media",
  parent_folder_id: null,
  mime_type: null,
  extension: null,
  size_bytes: null,
  media_type: null,
  provider_modified_at: null,
};
const video = {
  ...folder,
  id: "video-1",
  kind: "file",
  name: "Movie.mp4",
  path_display: "/Media/Movie.mp4",
  parent_folder_id: folder.id,
  mime_type: "video/mp4",
  extension: "mp4",
  size_bytes: 100,
  media_type: "video",
};
const documentFile = {
  ...video,
  id: "document-1",
  name: "Guide.pdf",
  mime_type: "application/pdf",
  extension: "pdf",
  media_type: null,
};
const archiveFile = {
  ...documentFile,
  id: "archive-1",
  account_id: archiveAccount.id,
  account_display_name: archiveAccount.display_name,
  name: "Archive.pdf",
  path_display: "/Archive.pdf",
  parent_folder_id: null,
};

const playback = {
  file_id: video.id,
  mode: "native",
  seekable: true,
  diagnostic: {
    format_name: "mp4",
    duration_ms: 120_000,
    width: 1920,
    height: 1080,
    video_codec: "h264",
    audio_codec: "aac",
    bit_rate: 1_000_000,
    frame_rate: 24,
  },
  subtitles: [],
  progress: null,
};

const apiMock = vi.hoisted(() => vi.fn());
// The player polls its cache status; answer it separately so the per-test
// playback mocks stay as they are. No throughput figure means no start gate.
vi.mock("@/lib/api", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...original,
    // Arguments pass through untouched: tests assert exact call shapes.
    api: (...args: [string, RequestInit?]) =>
      args[0].includes("/cache")
        ? Promise.resolve(args[0].endsWith("/release") ? undefined : {
            file_id: "video-1", size_bytes: 1000, cached_bytes: 0, disk_bytes: 0, extents: [],
            pinned: false, filling: false, failed: false, stalled_on_space: false, throughput_bytes_per_second: null,
          })
        : apiMock(...args),
  };
});

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <PlayerHostProvider>
        <FilesPage />
      </PlayerHostProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  Object.defineProperty(HTMLMediaElement.prototype, "pause", { configurable: true, value: vi.fn() });
  Object.defineProperty(document, "fullscreenEnabled", { configurable: true, value: false });
  Object.defineProperty(document, "fullscreenElement", { configurable: true, value: null });
  apiMock.mockReset();
  apiMock.mockImplementation((path: string) => {
    if (path === "/cloud-accounts") return Promise.resolve([account, archiveAccount]);
    if (path.endsWith("/playback")) return Promise.resolve(playback);
    if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
    if (path.endsWith("/progress")) return Promise.resolve(undefined);
    if (path.includes("folder_id=folder-1")) {
      return Promise.resolve({ items: [video, documentFile], total: 2 });
    }
    if (path.includes("q=Movie")) return Promise.resolve({ items: [video], total: 1 });
    if (path.includes("kind=file")) {
      return Promise.resolve({ items: [video, archiveFile], total: 2 });
    }
    if (path.includes("kind=folder")) return Promise.resolve({ items: [folder], total: 1 });
    return Promise.resolve({ items: [folder, video, archiveFile], total: 3 });
  });
});

describe("FilesPage", () => {
  it("renders a combined account view as thumbnail tiles and switches to list details", async () => {
    const { baseElement: container } = renderPage();
    expect(container.querySelector('[data-ui="file-command-center"]')).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "File commands" })).toBeInTheDocument();
    expect(await screen.findByText("Movie.mp4")).toBeInTheDocument();
    expect(screen.getByText("Archive.pdf")).toBeInTheDocument();
    expect(screen.getAllByText("MEGA Main").length).toBeGreaterThan(0);
    expect(screen.getByText("MEGA Archive")).toBeInTheDocument();

    // Only previewable files request a provider thumbnail.
    const images = container.querySelectorAll("img.tile-image");
    expect(images).toHaveLength(1);
    expect(images[0]).toHaveAttribute(
      "src",
      expect.stringContaining("/api/v1/files/video-1/thumbnail"),
    );
    expect(images[0]).toHaveAttribute("loading", "lazy");
    expect(screen.getByRole("button", { name: "Open Media" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Play Movie.mp4" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "List" }));
    expect(screen.getAllByText(/MEGA Main · main@example\.test/).length).toBeGreaterThan(0);
    expect(screen.getByText(/MEGA Archive · archive@example\.test/)).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Download" })).toHaveLength(2);
    expect(container.querySelector("img.tile-image")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Media/ }));
    expect(await screen.findByText("Guide.pdf")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Watch" })).toBeInTheDocument();
  });

  it("falls back to a styled tile when the provider has no thumbnail", async () => {
    const { baseElement: container } = renderPage();
    await screen.findByText("Movie.mp4");
    const image = container.querySelector("img.tile-image");
    expect(image).toBeInTheDocument();
    fireEvent.error(image as HTMLImageElement);
    expect(container.querySelector("img.tile-image")).not.toBeInTheDocument();
    expect(container.querySelectorAll(".tile-fallback").length).toBeGreaterThan(0);
  });

  it("switches Files only and Folders only using unified query parameters", async () => {
    renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(screen.getByRole("button", { name: "Files only" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        expect.stringMatching(/account_ids=account-1%2Caccount-2.*flat=true.*kind=file|kind=file.*account_ids=/),
      ),
    );
    expect(await screen.findByText("Archive.pdf")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Folders only" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith(expect.stringContaining("kind=folder")));
    expect(await screen.findByRole("button", { name: /Media/ })).toBeInTheDocument();
  });

  it("filters the unified query with account checkboxes", async () => {
    renderPage();
    const accountButton = await screen.findByRole("button", { name: /2 of 2 selected/ });
    fireEvent.click(accountButton);
    fireEvent.click(screen.getByRole("checkbox", { name: "MEGA Archive" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(expect.stringContaining("account_ids=account-1")),
    );
    expect(screen.getByRole("button", { name: /1 of 2 selected/ })).toBeInTheDocument();
  });

  it("searches selected accounts and preserves custom player controls", async () => {
    renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.change(screen.getByLabelText("Search selected accounts"), {
      target: { value: "Movie" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith(expect.stringContaining("q=Movie")));
    fireEvent.click(await screen.findByRole("button", { name: "Watch" }));
    expect(screen.getByRole("dialog", { name: "Playing Movie.mp4" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Play" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back 10 seconds" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Forward 10 seconds" })).toBeInTheDocument();
    expect(screen.getByRole("slider", { name: "Seek" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Player settings" }));
    expect(screen.getByRole("combobox", { name: "Playback speed" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Fullscreen" })).toBeInTheDocument();
    expect(screen.getByRole("slider", { name: "Volume" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("opens the player without forcing fullscreen and only enters it on request", async () => {
    const documentFullscreen = vi.fn(() => Promise.resolve());
    Object.defineProperty(document, "fullscreenEnabled", { configurable: true, value: true });
    Object.defineProperty(document, "fullscreenElement", { configurable: true, value: null });
    Object.defineProperty(document.documentElement, "requestFullscreen", {
      configurable: true,
      value: documentFullscreen,
    });
    const cardFullscreen = vi.fn(() => Promise.resolve());
    Object.defineProperty(HTMLElement.prototype, "requestFullscreen", {
      configurable: true,
      writable: true,
      value: cardFullscreen,
    });

    try {
      renderPage();
      await screen.findByText("Movie.mp4");
      fireEvent.click(screen.getByRole("button", { name: "Watch" }));
      expect(screen.getByRole("dialog", { name: "Playing Movie.mp4" })).toBeInTheDocument();
      expect(documentFullscreen).not.toHaveBeenCalled();
      expect(cardFullscreen).not.toHaveBeenCalled();

      fireEvent.click(await screen.findByRole("button", { name: "Fullscreen" }));
      await waitFor(() => expect(cardFullscreen).toHaveBeenCalledTimes(1));
      expect(documentFullscreen).not.toHaveBeenCalled();
    } finally {
      Reflect.deleteProperty(HTMLElement.prototype, "requestFullscreen");
    }
  });

  it("hides the popup control when Picture-in-Picture is unavailable", async () => {
    renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(await screen.findByRole("button", { name: "Watch" }));
    expect(screen.getByRole("dialog", { name: "Playing Movie.mp4" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Play in popup" })).not.toBeInTheDocument();
  });

  it("opens a popup window and offers a way back when Picture-in-Picture is supported", async () => {
    const request = vi.fn(async function (this: HTMLVideoElement) {
      this.dispatchEvent(new Event("enterpictureinpicture"));
      return {} as PictureInPictureWindow;
    });
    Object.defineProperty(document, "pictureInPictureEnabled", {
      configurable: true,
      value: true,
    });
    Object.defineProperty(HTMLVideoElement.prototype, "requestPictureInPicture", {
      configurable: true,
      writable: true,
      value: request,
    });

    try {
      renderPage();
      await screen.findByText("Movie.mp4");
      fireEvent.click(await screen.findByRole("button", { name: "Watch" }));
      const popup = await screen.findByRole("button", { name: "Play in popup" });
      fireEvent.click(popup);

      await waitFor(() => expect(request).toHaveBeenCalledTimes(1));
      expect(await screen.findByText("Playing in a popup window")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Bring it back" })).toBeInTheDocument();
      expect(screen.getByRole("dialog", { name: "Playing Movie.mp4" })).toHaveAttribute(
        "aria-modal",
        "false",
      );
    } finally {
      Reflect.deleteProperty(HTMLVideoElement.prototype, "requestPictureInPicture");
      Object.defineProperty(document, "pictureInPictureEnabled", {
        configurable: true,
        value: false,
      });
    }
  });

  it("opens video in a full modal stage with no drag or resize mode", async () => {
    const { baseElement } = renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(await screen.findByRole("button", { name: "Watch" }));
    const dialog = screen.getByRole("dialog", { name: "Playing Movie.mp4" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveClass("is-theater");
    const panel = baseElement.querySelector(".player-theater") as HTMLElement;
    expect(panel).toHaveFocus();
    expect(panel.style.width).toBe("");
    expect(baseElement.querySelector(".player-drag-handle")).toBeNull();
    expect(screen.queryByRole("button", { name: "Resize player" })).not.toBeInTheDocument();
    expect(document.body.style.overflow).toBe("hidden");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(document.body.style.overflow).not.toBe("hidden");
  });

  it("marks files from an expired account unavailable without touching the rest", async () => {
    apiMock.mockImplementation((path: string) => {
      if (path === "/cloud-accounts") {
        return Promise.resolve([
          account,
          { ...archiveAccount, status: "reauth_required", last_error_code: "REAUTH_REQUIRED" },
        ]);
      }
      return Promise.resolve({
        items: [video, { ...archiveFile, media_type: "video", name: "Archive.mp4" }],
        total: 2,
      });
    });

    renderPage();
    await screen.findByText("Movie.mp4");
    // The healthy account keeps playing; only the expired one is held back.
    expect(screen.getByRole("button", { name: "Play Movie.mp4" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Archive.mp4" })).toBeDisabled();
    expect(screen.getByText("Unavailable")).toBeInTheDocument();
    const reconnect = screen.getByRole("link", { name: "Reconnect account" });
    expect(reconnect).toHaveAttribute("href", "/accounts");
  });

  it("offers a reconnect when the stream probe reports an expired session", async () => {
    const { ApiError } = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    apiMock.mockImplementation((path: string) => {
      if (path === "/cloud-accounts") return Promise.resolve([account, archiveAccount]);
      if (path.endsWith("/playback")) return Promise.resolve(playback);
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      if (path.endsWith("/stream/probe")) {
        return Promise.reject(
          new ApiError("The cloud account must be reconnected", "REAUTH_REQUIRED", 401),
        );
      }
      return Promise.resolve({ items: [video], total: 1 });
    });

    const { baseElement: container } = renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(screen.getByRole("button", { name: "Watch" }));
    const media = await waitFor(() => {
      const node = container.querySelector("video");
      if (!node) throw new Error("no media element");
      return node;
    });
    fireEvent.error(media);

    expect(await screen.findByText("Reconnect this account")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Reconnect account" })).toHaveAttribute(
      "href",
      "/accounts",
    );
    expect(screen.getByText(/MEGA Main needs to be reconnected/)).toBeInTheDocument();
  });

  it("names an unreachable media service instead of showing generic copy", async () => {
    const { ApiError } = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
    apiMock.mockImplementation((path: string) => {
      if (path === "/cloud-accounts") return Promise.resolve([account, archiveAccount]);
      if (path.endsWith("/playback")) {
        // What the API returns when the MEGA bridge container is stopped: the
        // descriptor fails before any media element exists, so the probe path
        // never runs and this used to fall back to "could not be loaded".
        return Promise.reject(
          new ApiError("The cloud provider is unavailable", "PROVIDER_UNAVAILABLE", 503),
        );
      }
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      return Promise.resolve({ items: [video], total: 1 });
    });

    renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(screen.getByRole("button", { name: "Watch" }));

    expect(await screen.findByText("The media service is not reachable")).toBeInTheDocument();
    expect(screen.getByText(/not the MEGA service that streams your files/)).toBeInTheDocument();
    // Not an account problem, so it must not push the user to reconnect.
    expect(screen.queryByRole("link", { name: "Reconnect account" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("shows buffering feedback and nudges a stream that stops advancing", async () => {
    const probes: string[] = [];
    apiMock.mockImplementation((path: string) => {
      if (path === "/cloud-accounts") return Promise.resolve([account, archiveAccount]);
      if (path.endsWith("/playback")) return Promise.resolve(playback);
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      if (path.endsWith("/progress")) return Promise.resolve(undefined);
      if (path.endsWith("/stream/probe")) {
        probes.push(path);
        return Promise.resolve(undefined);
      }
      return Promise.resolve({ items: [video], total: 1 });
    });

    const { baseElement: container } = renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(screen.getByRole("button", { name: "Watch" }));
    const media = await waitFor(() => {
      const node = container.querySelector("video");
      if (!node) throw new Error("no media element");
      return node;
    });

    // A frozen picture must say so rather than looking broken.
    fireEvent.waiting(media);
    expect(await screen.findByText(/Buffering/)).toBeInTheDocument();

    // Playback resuming clears it without any further input.
    Object.defineProperty(media, "duration", { configurable: true, value: 600 });
    Object.defineProperty(media, "currentTime", { configurable: true, writable: true, value: 5 });
    fireEvent.timeUpdate(media);
    await waitFor(() => expect(screen.queryByText(/Buffering/)).not.toBeInTheDocument());
  });

  it("resumes the dropped stream at the last position instead of restarting", async () => {
    const probes: string[] = [];
    apiMock.mockImplementation((path: string) => {
      if (path === "/cloud-accounts") return Promise.resolve([account, archiveAccount]);
      if (path.endsWith("/playback")) return Promise.resolve(playback);
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      if (path.endsWith("/progress")) return Promise.resolve(undefined);
      if (path.endsWith("/stream/probe")) {
        probes.push(path);
        return Promise.resolve(undefined);
      }
      return Promise.resolve({ items: [video], total: 1 });
    });

    const { baseElement: container } = renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(screen.getByRole("button", { name: "Watch" }));
    const media = await waitFor(() => {
      const node = container.querySelector("video");
      if (!node) throw new Error("no media element");
      return node;
    });

    // Play to 42s, then drop the connection.
    Object.defineProperty(media, "duration", { configurable: true, value: 600 });
    Object.defineProperty(media, "currentTime", { configurable: true, writable: true, value: 42 });
    fireEvent.timeUpdate(media);
    fireEvent.error(media);

    await waitFor(() => expect(probes).toHaveLength(1));
    expect(await screen.findByText("Connection dropped · resuming")).toBeInTheDocument();

    // The reloaded element seeks back rather than starting from zero.
    const reloaded = container.querySelector("video") as HTMLVideoElement;
    Object.defineProperty(reloaded, "duration", { configurable: true, value: 600 });
    Object.defineProperty(reloaded, "currentTime", {
      configurable: true,
      writable: true,
      value: 0,
    });
    reloaded.play = vi.fn(() => Promise.resolve());
    fireEvent.loadedMetadata(reloaded);
    expect(reloaded.currentTime).toBe(42);
    expect(await screen.findByText("Reconnected at 0:42")).toBeInTheDocument();
  });

  it("sizes the video box to the real stream ratio with controls layered over it", async () => {
    // A vertical clip proves the frame follows probe diagnostics instead of 16:9.
    apiMock.mockImplementation((path: string) => {
      if (path === "/cloud-accounts") return Promise.resolve([account, archiveAccount]);
      if (path === `/files/${video.id}/playback`) {
        return Promise.resolve({
          ...playback,
          diagnostic: { ...playback.diagnostic, width: 1080, height: 1920 },
        });
      }
      if (path === `/files/${video.id}/neighbors`) {
        return Promise.resolve({ previous: null, next: null });
      }
      return Promise.resolve({ items: [folder, video, archiveFile], total: 3 });
    });

    const { baseElement: container } = renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(await screen.findByRole("button", { name: "Watch" }));
    const panel = screen.getByRole("dialog").querySelector("section") as HTMLElement;
    expect(panel.className).toContain("player-theater");

    await screen.findByRole("slider", { name: "Seek" });
    const box = container.querySelector(".player-video") as HTMLElement;
    expect(box.style.getPropertyValue("--player-ratio")).toBe(String(1080 / 1920));

    // Chrome is layered inside the frame, so no bar sits outside the picture.
    const top = container.querySelector(".player-scrim-top") as HTMLElement;
    const bottom = container.querySelector(".player-scrim-bottom") as HTMLElement;
    expect(box.contains(top)).toBe(true);
    expect(box.contains(bottom)).toBe(true);
    expect(container.querySelector(".player-titlebar")).not.toBeInTheDocument();
    expect(container.querySelector(".player-dock")).not.toBeInTheDocument();
    expect(screen.queryByRole("separator", { name: "Resize player" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Maximize" })).not.toBeInTheDocument();
  });

  it("keeps the window on the clip ratio with an unwrapped control row", async () => {
    apiMock.mockImplementation((path: string) => {
      if (path === "/cloud-accounts") return Promise.resolve([account, archiveAccount]);
      if (path.endsWith("/playback")) {
        return Promise.resolve({
          ...playback,
          diagnostic: { ...playback.diagnostic, width: 1080, height: 1920 },
        });
      }
      if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
      if (path.endsWith("/progress")) return Promise.resolve(undefined);
      return Promise.resolve({ items: [video], total: 1 });
    });

    const { baseElement: container } = renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(screen.getByRole("button", { name: "Watch" }));
    await screen.findByRole("slider", { name: "Seek" });

    // The window follows the real ratio, so a vertical clip gets no dark filler.
    const frame = container.querySelector(".player-video") as HTMLElement;
    expect(frame.style.getPropertyValue("--player-ratio")).toBe(String(1080 / 1920));

    // Wrapping inside the clipped frame is what hid the fullscreen button, so
    // the row must no longer carry the wrapping utility.
    const controls = container.querySelector(".player-controls") as HTMLElement;
    expect(controls.className).not.toContain("flex-wrap");
    expect(frame.contains(controls)).toBe(true);
    expect(screen.getByRole("button", { name: "Fullscreen" })).toBeInTheDocument();
    // Secondary controls carry the classes the container queries drop.
    expect(container.querySelector(".player-optional-extra")).toBeInTheDocument();
  });

  it("fades the overlay chrome away while a video plays and brings it back on pointer move", async () => {
    const { baseElement: container } = renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.click(screen.getByRole("button", { name: "Watch" }));
    const media = await waitFor(() => {
      const node = container.querySelector("video");
      if (!node) throw new Error("no media element");
      return node;
    });
    const frame = container.querySelector(".player-video") as HTMLElement;
    const bottom = container.querySelector(".player-scrim-bottom") as HTMLElement;

    // Paused or preparing, the controls stay put.
    expect(bottom.className).toContain("is-visible");

    fireEvent.canPlay(media);
    fireEvent.playing(media);
    await waitFor(
      () =>
        expect(
          (container.querySelector(".player-scrim-bottom") as HTMLElement).className,
        ).not.toContain("is-visible"),
      { timeout: 5000 },
    );
    expect(
      (container.querySelector(".player-video") as HTMLElement).className,
    ).toContain("player-immersive");

    fireEvent.pointerMove(frame);
    await waitFor(() =>
      expect(
        (container.querySelector(".player-scrim-bottom") as HTMLElement).className,
      ).toContain("is-visible"),
    );
  });

  it("preserves the search and folder context when changing kind", async () => {
    renderPage();
    await screen.findByText("Movie.mp4");
    fireEvent.change(screen.getByRole("textbox", { name: "Search selected accounts" }), { target: { value: "Movie" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    fireEvent.click(screen.getByRole("button", { name: "Files only" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith(expect.stringMatching(/kind=file.*q=Movie/)));
    expect(screen.getByRole("textbox", { name: "Search selected accounts" })).toHaveValue("Movie");
    fireEvent.click(screen.getByRole("button", { name: "All accounts" }));
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open Media" }));
    await screen.findByText("Guide.pdf");
    fireEvent.click(screen.getByRole("button", { name: "Files only" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith(expect.stringMatching(/kind=file.*folder_id=folder-1/)));
  });

  it("allows access to the file page beyond 500 results", async () => {
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) => path.startsWith("/files?") ? Promise.resolve({
      items: [{ ...video, name: path.includes("offset=500") ? "Last.mp4" : "First.mp4" }], total: 501,
    }) : fallback(path));
    renderPage();
    await screen.findByText("First.mp4");
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await screen.findByText("Last.mp4")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(await screen.findByText("First.mp4")).toBeInTheDocument();
  });
});
