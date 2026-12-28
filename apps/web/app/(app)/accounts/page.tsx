"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useState } from "react";
import { api, CloudAccount } from "@/lib/api";
import { formatRate } from "@/lib/format";
import { Icon } from "@/components/icons";
import { invalidateCloudContent } from "@/lib/query-invalidation";
import { SyncSchedule } from "@/components/sync-schedule";
import { useLibrarySync } from "@/lib/library-sync";

export default function AccountsPage() {
  const queryClient = useQueryClient();
  const accounts = useQuery({ queryKey: ["cloud-accounts"], queryFn: () => api<CloudAccount[]>("/cloud-accounts") });
  const syncStatus = useLibrarySync(Boolean(accounts.data?.length));
  const [showMegaForm, setShowMegaForm] = useState(false);
  const [displayName, setDisplayName] = useState("MEGA Main");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [editingAliasId, setEditingAliasId] = useState<string | null>(null);
  const [aliasInput, setAliasInput] = useState("");

  const connectMega = useMutation({
    mutationFn: (credentials: { email: string; password: string }) => api<CloudAccount>("/cloud-accounts/mega/connect", { method: "POST", body: JSON.stringify({ display_name: displayName, email: credentials.email, password: credentials.password }) }),
    onSuccess: async () => { setShowMegaForm(false); await invalidateCloudContent(queryClient); },
  });
  const testAccount = useMutation({
    mutationFn: (accountId: string) => api<CloudAccount>(`/cloud-accounts/${accountId}/test`, { method: "POST" }),
    onSettled: async () => { await invalidateCloudContent(queryClient); },
  });
  const disconnectAccount = useMutation({
    mutationFn: (accountId: string) => api<void>(`/cloud-accounts/${accountId}`, { method: "DELETE" }),
    onSuccess: async () => { await invalidateCloudContent(queryClient); },
  });
  const renameAccount = useMutation({
    mutationFn: ({ accountId, displayName }: { accountId: string; displayName: string }) =>
      api<CloudAccount>(`/cloud-accounts/${accountId}`, {
        method: "PATCH",
        body: JSON.stringify({ display_name: displayName }),
      }),
    onSuccess: async () => {
      setEditingAliasId(null);
      await invalidateCloudContent(queryClient);
    },
  });

  function submitMega(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const credentials = { email, password };
    setPassword("");
    connectMega.mutate(credentials);
  }

  const connected = accounts.data ?? [];
  const actionError = connectMega.error ?? testAccount.error ?? disconnectAccount.error ?? renameAccount.error;

  return (
    <main className="page-enter mx-auto w-full max-w-[1400px] p-4 sm:p-6 lg:p-8">
      <header className="flex flex-col gap-4 border-b border-[var(--line)] pb-6 lg:flex-row lg:items-end lg:justify-between">
        <div className="max-w-3xl">
          <p className="eyebrow">Cloud accounts</p>
          <h1 className="mt-3 text-2xl font-bold tracking-[-0.03em] sm:text-3xl">Connect your storage</h1>
          <p className="mt-3 text-sm leading-6 text-[var(--muted)]">
            MEGA credentials authenticate once against the isolated official MEGAcmd service. Your password is discarded after the request.
          </p>
        </div>
        <span className="status-pill w-fit shrink-0">
          <span className="status-dot" data-state={connected.length > 0 ? undefined : "disabled"} />
          <span className="numeric">{connected.length}</span> connected
        </span>
      </header>

      {accounts.isPending && <AccountSkeletons />}
      {accounts.isError && <ErrorMessage message={accounts.error.message} />}
      {actionError && <ErrorMessage message={actionError.message} />}

      {connected.length > 0 && (
        <section className="mt-8" aria-label="Connected accounts">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-bold">Connected accounts</h2>
            <span className="text-xs text-[var(--muted)]">MEGAcmd sessions</span>
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            {connected.map((account, index) => (
              <article
                key={account.id}
                className="surface-card interactive-card stagger-card flex flex-col rounded-xl p-4 sm:p-5"
                style={{ "--stagger": index } as React.CSSProperties}
              >
                <div className="flex items-start gap-3">
                  <ProviderIcon provider="mega" />
                  <div className="min-w-0 flex-1">
                    <div className="flex min-w-0 flex-wrap items-center gap-2">
                      {editingAliasId === account.id ? (
                        <form
                          className="flex min-w-0 flex-1 items-center gap-2"
                          onSubmit={(event) => {
                            event.preventDefault();
                            renameAccount.mutate({ accountId: account.id, displayName: aliasInput });
                          }}
                        >
                          <input
                            aria-label={`Alias for ${account.display_name}`}
                            value={aliasInput}
                            onChange={(event) => setAliasInput(event.target.value)}
                            className="field-control min-w-0 flex-1"
                            maxLength={120}
                            autoFocus
                          />
                          <button
                            type="submit"
                            disabled={!aliasInput.trim() || renameAccount.isPending}
                            className="btn-primary"
                          >
                            Save
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingAliasId(null)}
                            className="btn-secondary"
                          >
                            Cancel
                          </button>
                        </form>
                      ) : (
                        <>
                          <h3 className="min-w-0 truncate text-base font-bold">{account.display_name}</h3>
                          <button
                            type="button"
                            onClick={() => {
                              setEditingAliasId(account.id);
                              setAliasInput(account.display_name);
                            }}
                            className="btn-ghost min-h-8 px-2 text-xs"
                            aria-label={`Edit alias ${account.display_name}`}
                          >
                            Edit alias
                          </button>
                        </>
                      )}
                      <span className="status-pill shrink-0">
                        <span className="status-dot" data-state={account.status === "connected" ? undefined : "error"} />
                        {account.status.replaceAll("_", " ")}
                      </span>
                      {!account.enabled && <span className="badge shrink-0">Disabled</span>}
                    </div>
                    <p className="mt-1 truncate text-sm text-[var(--muted)]">
                      MEGA · {account.provider_account_id}
                      {account.throughput_bytes_per_sec !== null && ` · ${formatRate(account.throughput_bytes_per_sec)} measured`}
                    </p>
                    <p className="numeric mt-2 text-xs text-[var(--muted)]">
                      {account.last_checked_at ? `Last checked ${new Date(account.last_checked_at).toLocaleString()}` : "Connection has not been checked yet"}
                    </p>
                  </div>
                </div>

                <SyncSchedule account={account} job={syncStatus.data?.find((job) => job.account_id === account.id)} />
                {account.last_error_message && (
                  <p className="error-banner mt-4 break-words">{account.last_error_message}</p>
                )}

                <div className="mt-5 flex flex-wrap gap-2 border-t border-[var(--line)] pt-4">
                  {account.status !== "connected" && (
                    <button
                      type="button"
                      onClick={() => {
                        setDisplayName(account.display_name);
                        setEmail(account.provider_account_id);
                        setShowMegaForm(true);
                        window.setTimeout(() => document.getElementById("mega-connect-panel")?.scrollIntoView({ behavior: "smooth", block: "center" }), 0);
                      }}
                      className="btn-primary"
                    >
                      <Icon name="refresh" size={17} />Reconnect
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={!account.capabilities.check_connection || testAccount.isPending}
                    onClick={() => testAccount.mutate(account.id)}
                    className="btn-secondary"
                  >
                    {testAccount.isPending ? <span className="reel" aria-hidden="true" /> : <Icon name="refresh" size={17} />}{testAccount.isPending ? "Testing…" : "Test connection"}
                  </button>
                  <button
                    type="button"
                    disabled={!account.capabilities.disconnect || disconnectAccount.isPending}
                    onClick={() => { if (window.confirm(`Disconnect ${account.display_name}? This removes its local index, watch progress and offline copies. Files on MEGA stay unchanged.`)) disconnectAccount.mutate(account.id); }}
                    className="btn-danger"
                  >
                    {disconnectAccount.isPending ? <span className="reel" aria-hidden="true" /> : <Icon name="logout" size={17} />}{disconnectAccount.isPending ? "Disconnecting…" : "Disconnect"}
                  </button>
                </div>
              </article>
            ))}
          </div>
        </section>
      )}

      <section className="mt-8" aria-labelledby="providers-title">
        <div className="mb-4">
          <p className="eyebrow">Provider directory</p>
          <h2 id="providers-title" className="mt-2 text-xl font-bold tracking-[-0.02em]">Available cloud providers</h2>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <article className="surface-card flex flex-col rounded-xl p-4 sm:p-6">
            <ProviderHeading provider="mega" name="MEGA" status="Available" />
            <p className="mt-4 text-sm font-semibold text-[var(--ink)]">Official MEGAcmd</p>
            <p className="mt-2 flex-1 text-sm leading-6 text-[var(--muted)]">
              Connect an account to sync read-only metadata, browse, search, stream supported media, and download individual files.
            </p>
            <button
              type="button"
              aria-expanded={showMegaForm}
              aria-controls="mega-connect-panel"
              onClick={() => setShowMegaForm((visible) => !visible)}
              className="btn-primary mt-6 w-full"
            >
              {showMegaForm ? <><Icon name="close" size={18} />Cancel</> : <><Icon name="cloud" size={18} />Connect MEGA</>}
            </button>
          </article>
          <article className="surface-card flex flex-col rounded-xl p-4 sm:p-6">
            <ProviderHeading provider="terabox" name="TeraBox" status="Not available" />
            <p className="mt-4 text-sm font-semibold text-[var(--muted-strong)]">Authorization pending</p>
            <p className="mt-2 flex-1 text-sm leading-6 text-[var(--muted)]">
              TeraBox requires verified server-side application credentials and authorization API details before this integration can be enabled.
            </p>
            <button type="button" disabled className="btn-secondary mt-6 w-full">
              <Icon name="lock" size={18} />TeraBox setup required
            </button>
          </article>
        </div>
      </section>

      {showMegaForm && (
        <section id="mega-connect-panel" className="panel mt-6 rounded-xl p-4 sm:p-6" aria-labelledby="mega-form-title">
          <div className="flex items-start gap-3">
            <ProviderIcon provider="mega" />
            <div className="min-w-0">
              <p className="eyebrow">Secure connection</p>
              <h2 id="mega-form-title" className="mt-2 text-xl font-bold tracking-[-0.02em]">Sign in to MEGA</h2>
            </div>
          </div>
          <p className="mt-4 max-w-3xl text-sm leading-6 text-[var(--muted)]">
            Your email and password are sent once over your local connection to the isolated official MEGAcmd service and then discarded. Cloudway stores only the resulting encrypted MEGA session, which is never exposed to the browser. Disconnecting invalidates that session.
          </p>
          <form className="mt-6 grid gap-4 lg:grid-cols-2" onSubmit={submitMega}>
            <Field label="Friendly name" value={displayName} onChange={setDisplayName} autoComplete="off" />
            <Field label="MEGA email" type="email" value={email} onChange={setEmail} autoComplete="username" />
            <Field label="MEGA password" type="password" value={password} onChange={setPassword} autoComplete="current-password" />
            <div className="flex items-end">
              <button disabled={connectMega.isPending} className="btn-primary w-full">
                {connectMega.isPending && <span className="reel" aria-hidden="true" />}
                {connectMega.isPending ? "Authenticating with MEGA…" : "Connect MEGA account"}
              </button>
            </div>
          </form>
        </section>
      )}

      <section className="surface-card mt-8 flex gap-3 rounded-xl p-4 text-sm leading-6 text-[var(--muted)] sm:p-5">
        <Icon name="shield" className="mt-0.5 shrink-0 text-[var(--muted-strong)]" />
        <p className="min-w-0">
          Each connected account uses a separate MEGAcmd home directory. Accounts never share a command server. Listing, individual downloads, and supported media streaming become available after metadata sync; write operations are not supported.
        </p>
      </section>
    </main>
  );
}

function ProviderIcon({ provider }: { provider: "mega" | "terabox" }) {
  return (
    <span className="grid h-11 w-11 shrink-0 place-items-center rounded-lg border border-[var(--line)] bg-[var(--surface-2)] text-base font-bold text-[var(--ink)]" aria-hidden="true">
      {provider === "mega" ? "M" : "T"}
    </span>
  );
}

function ProviderHeading({ provider, name, status }: { provider: "mega" | "terabox"; name: string; status: string }) {
  return (
    <div>
      <div className="flex items-start justify-between gap-3">
        <ProviderIcon provider={provider} />
        <span className="status-pill shrink-0">
          <span className="status-dot" data-state={provider === "mega" ? undefined : "disabled"} />
          {status}
        </span>
      </div>
      <h3 className="mt-4 text-xl font-bold tracking-[-0.02em]">{name}</h3>
    </div>
  );
}

function AccountSkeletons() {
  return (
    <div className="mt-8 grid gap-4 xl:grid-cols-2" aria-live="polite">
      <span className="sr-only">Loading cloud accounts…</span>
      {[0, 1].map((item) => (
        <div key={item} className="surface-card rounded-xl p-4 sm:p-5" style={{ "--i": item * 3 } as React.CSSProperties}>
          <div className="skeleton h-11 w-11" style={{ "--i": item * 3 } as React.CSSProperties} />
          <div className="skeleton mt-5 h-5 w-40 max-w-full" style={{ "--i": item * 3 + 1 } as React.CSSProperties} />
          <div className="skeleton mt-3 h-3 w-64 max-w-full" style={{ "--i": item * 3 + 2 } as React.CSSProperties} />
        </div>
      ))}
    </div>
  );
}

function ErrorMessage({ message }: { message: string }) {
  return <p className="error-banner mt-5" role="alert">{message}</p>;
}

function Field({ label, value, onChange, type = "text", autoComplete }: { label: string; value: string; onChange: (value: string) => void; type?: string; autoComplete: string }) {
  return (
    <label className="field-label">
      {label}
      <input
        required
        type={type}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        autoComplete={autoComplete}
        className="field-control mt-2 font-normal"
      />
    </label>
  );
}
