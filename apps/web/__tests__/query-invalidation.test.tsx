import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import AccountsPage from "@/app/(app)/accounts/page";
import { api } from "@/lib/api";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (original) => ({ ...await original<typeof import("@/lib/api")>(), api: apiMock }));

function LibraryConsumer() {
  const query = useQuery({ queryKey: ["library-files", "shelf", "main"], queryFn: () => api<{ alias: string }>("/files?flat=true") });
  return <p>Library alias: {query.data?.alias}</p>;
}

it("refreshes a fresh Library query after changing an account alias", async () => {
  let alias = "Old alias";
  apiMock.mockImplementation((path: string, init?: RequestInit) => {
    if (path === "/cloud-accounts/sync-status") return Promise.resolve([]);
    if (init?.method === "PATCH") alias = JSON.parse(String(init.body)).display_name;
    if (path.startsWith("/files?")) return Promise.resolve({ alias });
    const account = { id: "main", display_name: alias, provider: "mega", provider_account_id: "test@example.test", status: "connected", enabled: true, capabilities: { check_connection: true, disconnect: true } };
    return Promise.resolve(path === "/cloud-accounts" ? [account] : account);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  render(<QueryClientProvider client={client}><AccountsPage /><LibraryConsumer /></QueryClientProvider>);
  await screen.findByText("Library alias: Old alias");
  fireEvent.click(screen.getByRole("button", { name: "Edit alias Old alias" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Alias for Old alias" }), { target: { value: "New alias" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.getByText("Library alias: New alias")).toBeInTheDocument());
  client.clear();
});
