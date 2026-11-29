import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import AccountsPage from "@/app/(app)/accounts/page";
import { EmptyAccounts } from "@/components/empty-accounts";

const apiMock = vi.hoisted(() => vi.fn().mockResolvedValue([]));

vi.mock("@/lib/api", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/api")>();
  return { ...original, api: apiMock };
});

function renderAccountsPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <AccountsPage />
    </QueryClientProvider>,
  );
}

describe("EmptyAccounts", () => {
  it("links users to cloud account setup", () => {
    render(<EmptyAccounts />);
    expect(screen.getByRole("heading", { name: "No accounts connected" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add cloud account" })).toHaveAttribute(
      "href",
      "/accounts",
    );
  });

  it("shows provider setup information", async () => {
    renderAccountsPage();
    expect(screen.getByRole("heading", { name: "TeraBox" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "MEGA" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "TeraBox setup required" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Connect MEGA" })).toBeEnabled();
    await waitFor(() => expect(screen.queryByText("Loading cloud accounts…")).not.toBeInTheDocument());
  });
});

describe("Measured throughput", () => {
  const account = {
    id: "11111111-1111-1111-1111-111111111111",
    provider: "mega",
    display_name: "MEGA Main",
    provider_account_id: "owner@example.test",
    status: "connected",
    enabled: true,
    last_checked_at: null,
    last_error_code: null,
    last_error_message: null,
    created_at: "2026-08-01T00:00:00Z",
    updated_at: "2026-08-01T00:00:00Z",
    throughput_bytes_per_sec: 512 * 1024,
    throughput_sampled_at: "2026-09-17T10:00:00Z",
    capabilities: {
      check_connection: true,
      disconnect: true,
      list_root: true,
      download: true,
      streaming: true,
    },
  };

  it("shows the measured rate next to the account when present", async () => {
    apiMock.mockResolvedValue([account]);
    renderAccountsPage();
    await waitFor(() => expect(screen.getByText(/512 KB\/s measured/)).toBeInTheDocument());
  });

  it("renders nothing extra when no sample exists", async () => {
    apiMock.mockResolvedValue([
      { ...account, throughput_bytes_per_sec: null, throughput_sampled_at: null },
    ]);
    renderAccountsPage();
    await waitFor(() => expect(screen.getByText(/owner@example\.test/)).toBeInTheDocument());
    expect(screen.queryByText(/measured/)).not.toBeInTheDocument();
  });
});

describe("MEGA credential form", () => {
  it("submits email and password once and clears the password field", async () => {
    apiMock.mockClear();
    renderAccountsPage();
    await waitFor(() =>
      expect(screen.queryByText("Loading cloud accounts…")).not.toBeInTheDocument(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Connect MEGA" }));

    const email = screen.getByLabelText("MEGA email");
    const password = screen.getByLabelText("MEGA password");
    expect(password).toHaveAttribute("type", "password");
    expect(password).toHaveAttribute("autocomplete", "current-password");

    fireEvent.change(email, { target: { value: "mega-test@example.test" } });
    fireEvent.change(password, { target: { value: "synthetic-form-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect MEGA account" }));

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/cloud-accounts/mega/connect",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            display_name: "MEGA Main",
            email: "mega-test@example.test",
            password: "synthetic-form-password",
          }),
        }),
      ),
    );
    await waitFor(() =>
      expect(screen.queryByRole("heading", { name: "Sign in to MEGA" })).not.toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Connect MEGA" }));
    expect(screen.getByLabelText("MEGA password")).toHaveValue("");
  });
});
