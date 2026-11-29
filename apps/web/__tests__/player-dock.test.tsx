import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { PlayerHostProvider, usePlayerHost } from "@/components/player-host";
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

const descriptor: PlaybackDescriptor = {
  file_id: item.id,
  mode: "native",
  seekable: true,
  provisional: false,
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
vi.mock("@/lib/api", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/api")>();
  return { ...original, api: (...args: [string, RequestInit?]) => apiMock(...args) };
});

beforeEach(() => {
  apiMock.mockReset();
  apiMock.mockImplementation((path: string) => {
    if (path.endsWith("/playback")) return Promise.resolve(descriptor);
    if (path.endsWith("/neighbors")) return Promise.resolve({ previous: null, next: null });
    if (path.includes("/cache")) {
      return Promise.resolve(
        path.endsWith("/release")
          ? undefined
          : {
              file_id: item.id, size_bytes: 1000, cached_bytes: 0, disk_bytes: 0, extents: [],
              pinned: false, filling: false, failed: false, stalled_on_space: false,
              throughput_bytes_per_second: null,
            },
      );
    }
    return Promise.resolve(undefined);
  });
  Object.defineProperty(HTMLMediaElement.prototype, "play", { configurable: true, value: vi.fn(() => Promise.resolve()) });
  Object.defineProperty(HTMLMediaElement.prototype, "pause", { configurable: true, value: vi.fn() });
  Object.defineProperty(document, "pictureInPictureEnabled", { configurable: true, value: false });
});

/** Stands in for the workspace: two "routes" under one host, like the real app. */
function Workspace() {
  const [route, setRoute] = useState<"library" | "accounts">("library");
  return (
    <PlayerHostProvider>
      <nav>
        <button onClick={() => setRoute("library")}>Go to library</button>
        <button onClick={() => setRoute("accounts")}>Go to accounts</button>
      </nav>
      {route === "library" ? <Library /> : <p>Accounts page</p>}
    </PlayerHostProvider>
  );
}

function Library() {
  const { open, playing } = usePlayerHost();
  return (
    <div>
      <p>Library page</p>
      <button onClick={() => open(item)}>Open Movie</button>
      <p data-testid="now-playing">{playing?.name ?? "nothing"}</p>
    </div>
  );
}

function renderWorkspace() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <Workspace />
    </QueryClientProvider>,
  );
}

async function openMovie() {
  fireEvent.click(screen.getByRole("button", { name: "Open Movie" }));
  await waitFor(() => expect(document.querySelector("video")).toBeInTheDocument());
  return document.querySelector("video") as HTMLVideoElement;
}

describe("minimised player", () => {
  it("docks into the corner without reloading the picture, then expands again", async () => {
    renderWorkspace();
    const video = await openMovie();
    const overlay = document.querySelector(".player-overlay") as HTMLElement;
    expect(overlay).toHaveClass("is-theater");
    expect(overlay).toHaveAttribute("aria-modal", "true");

    fireEvent.click(await screen.findByRole("button", { name: "Minimize player" }));

    expect(overlay).toHaveClass("is-dock");
    expect(overlay).toHaveAttribute("aria-modal", "false");
    // The very same element keeps playing: nothing was torn down and rebuilt.
    expect(document.querySelector("video")).toBe(video);

    fireEvent.click(screen.getByRole("button", { name: "Expand player" }));
    expect(overlay).toHaveClass("is-theater");
    expect(document.querySelector("video")).toBe(video);
  });

  it("leaves the rest of the app usable while docked, and modal again when expanded", async () => {
    renderWorkspace();
    await openMovie();
    const page = screen.getByText("Library page").closest("div") as HTMLElement;

    // As a theater the page behind the player is inert: it is a modal dialog.
    expect(page.closest("[inert]")).not.toBeNull();

    fireEvent.click(await screen.findByRole("button", { name: "Minimize player" }));

    expect(page.closest("[inert]")).toBeNull();
    expect(document.body.style.overflow).not.toBe("hidden");

    fireEvent.click(screen.getByRole("button", { name: "Expand player" }));
    expect(page.closest("[inert]")).not.toBeNull();
  });

  it("keeps playing across route changes", async () => {
    renderWorkspace();
    const video = await openMovie();
    fireEvent.click(await screen.findByRole("button", { name: "Minimize player" }));

    fireEvent.click(screen.getByRole("button", { name: "Go to accounts" }));

    expect(screen.getByText("Accounts page")).toBeInTheDocument();
    expect(screen.queryByText("Library page")).not.toBeInTheDocument();
    expect(document.querySelector("video")).toBe(video);
    expect(document.querySelector(".player-overlay")).toHaveClass("is-dock");

    // And the page it left still knows what is playing when you come back.
    fireEvent.click(screen.getByRole("button", { name: "Go to library" }));
    expect(screen.getByTestId("now-playing")).toHaveTextContent("Movie.mp4");
  });

  it("toggles with the i key only while focus is inside the player", async () => {
    renderWorkspace();
    await openMovie();
    const overlay = document.querySelector(".player-overlay") as HTMLElement;

    fireEvent.keyDown(document.body, { key: "i" });
    expect(overlay).toHaveClass("is-dock");

    // Docked, shortcuts must not hijack typing or scrolling elsewhere on the page.
    fireEvent.keyDown(document.body, { key: "i" });
    expect(overlay).toHaveClass("is-dock");

    const control = screen.getByRole("button", { name: "Expand player" });
    act(() => control.focus());
    fireEvent.keyDown(control, { key: "i" });
    expect(overlay).toHaveClass("is-theater");
  });

  it("closing from the dock removes the player entirely", async () => {
    renderWorkspace();
    await openMovie();
    fireEvent.click(await screen.findByRole("button", { name: "Minimize player" }));

    fireEvent.click(screen.getByRole("button", { name: "Close" }));

    await waitFor(() => expect(document.querySelector(".player-overlay")).not.toBeInTheDocument());
    expect(screen.getByTestId("now-playing")).toHaveTextContent("nothing");
  });
});
