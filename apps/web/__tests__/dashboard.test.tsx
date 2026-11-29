import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import DashboardPage from "@/app/(app)/dashboard/page";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/api")>();
  return { ...original, api: apiMock };
});

function renderDashboard() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <DashboardPage />
    </QueryClientProvider>,
  );
}

describe("DashboardPage", () => {
  it("renders production workspace landmarks with real account status", async () => {
    apiMock.mockResolvedValueOnce([
      {
        id: "account-1",
        provider: "mega",
        display_name: "Primary MEGA",
        provider_account_id: "user@example.test",
        status: "connected",
        enabled: true,
        last_checked_at: null,
        last_error_code: null,
        last_error_message: null,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
        capabilities: { check_connection: true, disconnect: true, list_root: true, download: true, streaming: true },
      },
    ]);
    const { container } = renderDashboard();
    expect(container.querySelector('[data-ui="dark-workspace"]')).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Your cloud, ready when you are." })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Primary MEGA" })).toBeInTheDocument();
    expect(screen.getByText("1 active")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Browse files/ })).toHaveAttribute("href", "/files");
  });
});
