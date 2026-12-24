import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CacheSettings } from "@/components/cache-settings";

const request = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ api: request }));

afterEach(() => {
  vi.restoreAllMocks();
  request.mockReset();
});

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const entries = [{ disk_bytes: 1024, pinned: true }, { disk_bytes: 2048, pinned: false }];
  request.mockResolvedValue({ total_bytes: 3072, max_bytes: 8192, entries });
  render(<QueryClientProvider client={client}><CacheSettings /></QueryClientProvider>);
}

it("shows disk usage and refreshes after clearing only temporary media", async () => {
  setup();
  expect(await screen.findByText("3.0 KB")).toBeInTheDocument();
  expect(screen.getByText("1.0 KB")).toBeInTheDocument();
  expect(screen.getByText("2.0 KB")).toBeInTheDocument();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  request.mockResolvedValueOnce(undefined).mockResolvedValue({
    total_bytes: 1024, max_bytes: 8192, entries: [{ disk_bytes: 1024, pinned: true }],
  });
  const button = screen.getByRole("button", { name: "Clear temporary files" });
  fireEvent.click(button);
  await waitFor(() => expect(request).toHaveBeenCalledWith("/cache", { method: "DELETE" }));
  expect(await screen.findByText("0 B")).toBeInTheDocument();
  expect(button).toBeDisabled();
});

it("does not send a delete request when clearing is cancelled", async () => {
  setup();
  await screen.findByText("3.0 KB");
  vi.spyOn(window, "confirm").mockReturnValue(false);
  fireEvent.click(screen.getByRole("button", { name: "Clear temporary files" }));
  expect(request).toHaveBeenCalledTimes(1);
});
