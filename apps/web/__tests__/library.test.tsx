import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { PlayerHostProvider } from "@/components/player-host";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LibraryPage from "@/app/(app)/library/page";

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

const video = {
  id: "video-1",
  account_id: account.id,
  account_display_name: account.display_name,
  provider: "mega",
  kind: "file",
  name: "Movie.mp4",
  path_display: "/Media/Movie.mp4",
  parent_folder_id: "folder-1",
  mime_type: "video/mp4",
  extension: "mp4",
  size_bytes: 1000,
  media_type: "video",
  provider_modified_at: "2026-08-01T00:00:00Z",
};
const song = {
  ...video,
  id: "audio-1",
  name: "Track.mp3",
  mime_type: "audio/mpeg",
  extension: "mp3",
  media_type: "audio",
  provider_modified_at: "2026-08-05T00:00:00Z",
};
const archived = {
  ...video,
  id: "video-2",
  account_id: archiveAccount.id,
  account_display_name: archiveAccount.display_name,
  name: "Archive clip.mp4",
  provider_modified_at: "2026-08-09T00:00:00Z",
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
        <LibraryPage />
      </PlayerHostProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  apiMock.mockReset();
  apiMock.mockImplementation((path: string) => {
    if (path === "/cloud-accounts") return Promise.resolve([account, archiveAccount]);
    if (path.endsWith("/playback")) return Promise.resolve({ file_id: "video-1", mode: "native", seekable: true,
      diagnostic: { format_name: "mp4", duration_ms: 120000, width: 1920, height: 1080, video_codec: "h264", audio_codec: "aac", bit_rate: null, frame_rate: 24 }, subtitles: [], progress: null });
    if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
    if (path.startsWith("/files?")) {
      const params = new URL(path, "http://test").searchParams;
      const term = params.get("q")?.toLowerCase() ?? "";
      const items = [archived, song, video].filter((item) =>
        (!params.get("media_type") || item.media_type === params.get("media_type")) &&
        (!params.get("account_id") || item.account_id === params.get("account_id")) &&
        (!term || item.name.toLowerCase().includes(term) || item.account_display_name.toLowerCase().includes(term)));
      return Promise.resolve({ items, total: items.length, total_bytes: items.reduce((sum, item) => sum + item.size_bytes, 0) });
    }
    return Promise.resolve({ items: [], total: 0 });
  });
});

describe("LibraryPage", () => {
  it("shows one collection across accounts without account shelves or duplicate files", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Play Movie.mp4" });
    expect(apiMock).toHaveBeenCalledWith("/files?flat=true&kind=file&limit=100&sort=newest&offset=0");
    expect(apiMock.mock.calls.some(([path]) => /account_id/.test(String(path)))).toBe(false);
    expect(screen.queryByRole("region", { name: "MEGA Main" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "MEGA Archive" })).not.toBeInTheDocument();
    const results = screen.getByRole("region", { name: "Library results" });
    expect(within(results).getAllByRole("button", { name: /^Play / }).map(button => button.getAttribute("aria-label")))
      .toEqual(["Play Archive clip.mp4", "Play Track.mp3", "Play Movie.mp4"]);
  });

  it("streams a muted preview only after a deliberate hover", async () => {
    const { container } = renderPage();
    await screen.findByRole("button", { name: "Play Archive clip.mp4" });

    const tile = container.querySelector(".card-tile") as HTMLElement;
    expect(container.querySelector(".card-preview")).not.toBeInTheDocument();

    // A pointer sweeping across the rail must not start any stream.
    fireEvent.pointerEnter(tile);
    fireEvent.pointerLeave(tile);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 900));
    });
    expect(container.querySelector(".card-preview")).not.toBeInTheDocument();

    fireEvent.pointerEnter(tile);
    const preview = (await waitFor(
      () => {
        const node = container.querySelector(".card-preview");
        if (!node) throw new Error("preview not started");
        return node;
      },
      { timeout: 2500 },
    )) as HTMLVideoElement;
    expect(preview.muted).toBe(true);
    expect(preview.getAttribute("src")).toContain("/files/video-2/stream");

    // Undecodable formats fall back to the still instead of showing an error.
    fireEvent.error(preview);
    await waitFor(() => expect(container.querySelector(".card-preview")).not.toBeInTheDocument());
  });

  it("never lets the tile and the player hold the morph name at once", async () => {
    const names: string[][] = [];
    Object.defineProperty(document, "startViewTransition", {
      configurable: true,
      value: (callback: () => void) => {
        callback();
        // Snapshot after the update: this is the state the browser captures,
        // and a duplicate name here aborts the transition.
        names.push(
          Array.from(document.querySelectorAll<HTMLElement>("[style*='view-transition-name']")).map(
            (node) => node.style.viewTransitionName,
          ),
        );
        return {
          finished: Promise.resolve(),
          ready: Promise.resolve(),
          updateCallbackDone: Promise.resolve(),
        };
      },
    });

    try {
      renderPage();
      await screen.findByRole("button", { name: "Play Archive clip.mp4" });
      fireEvent.click(screen.getAllByRole("button", { name: /^Play / })[0]!);
      expect(await screen.findByRole("dialog")).toBeInTheDocument();

      const duplicates = names.flat().filter((name) => name === "player-morph");
      expect(duplicates.length).toBeLessThanOrEqual(1);
    } finally {
      Reflect.deleteProperty(document, "startViewTransition");
    }
  });

  it("switches grid, compact, and list while preserving filters and remembering the view", async () => {
    const { container, unmount } = renderPage();
    await screen.findByRole("button", { name: "Play Movie.mp4" });
    fireEvent.click(screen.getByRole("button", { name: "Videos" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Play Track.mp3" })).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "List view" }));
    expect(container.querySelector('[data-layout="list"]')).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Videos" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "2 per row view" }));
    expect(container.querySelector('[data-layout="compact"]')).toBeInTheDocument();
    expect(window.localStorage.getItem("cloudway-library-layout")).toBe("compact");
    unmount();
    renderPage();
    expect(screen.getByRole("button", { name: "2 per row view" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "4 per row view" }));
    expect(screen.getByRole("button", { name: "4 per row view" })).toHaveAttribute("aria-pressed", "true");
  });

  it("sorts the combined results on the server", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Play Movie.mp4" });
    fireEvent.change(screen.getByRole("combobox", { name: "Sort library" }), { target: { value: "name" } });
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith(expect.stringContaining("sort=name&offset=0")));
  });

  it("filters the whole library from one field and opens the player", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Play Archive clip.mp4" });

    fireEvent.change(screen.getByRole("searchbox", { name: "Filter the library" }), {
      target: { value: "archive" },
    });
    await waitFor(() =>
      expect(screen.queryByRole("region", { name: "MEGA Main" })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("region", { name: "Library results" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Play Movie.mp4" })).not.toBeInTheDocument());

    fireEvent.click(await screen.findByRole("button", { name: "Play Archive clip.mp4" }));
    expect(
      await screen.findByRole("dialog", { name: "Playing Archive clip.mp4" }),
    ).toBeInTheDocument();
  });

  it("pages beyond the shelf cap and searches the server beyond the first page", async () => {
    const fallback = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string) => {
      if (!path.startsWith("/files?")) return fallback(path);
      const params = new URL(path, "http://test").searchParams;
      if (params.get("q")) return Promise.resolve({ items: [{ ...video, name: "Last remote file.mp4" }], total: 1, total_bytes: 1000 });
      return Promise.resolve({ items: [{ ...video, name: params.get("offset") === "100" ? "Page two.mp4" : "Page one.mp4" }], total: 501, total_bytes: 501000 });
    });
    renderPage();
    await screen.findByRole("button", { name: "Play Page one.mp4" });
    expect(screen.getByText("501", { selector: "strong.numeric" })).toBeInTheDocument();
    await screen.findByRole("region", { name: "Library results" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Next page" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await screen.findByRole("button", { name: "Play Page two.mp4" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "remote" } });
    expect(await screen.findByRole("button", { name: "Play Last remote file.mp4" })).toBeInTheDocument();
    expect(apiMock).toHaveBeenCalledWith(expect.stringMatching(/offset=0.*q=remote/));
  });
});
