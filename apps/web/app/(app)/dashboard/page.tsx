"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api, CloudAccount } from "@/lib/api";
import { EmptyAccounts } from "@/components/empty-accounts";
import { Icon, type IconName } from "@/components/icons";

const capabilities = [
  "On-demand metadata sync",
  "Account-wide search",
  "Individual stream and download",
];

export default function DashboardPage() {
  const accounts = useQuery({ queryKey: ["cloud-accounts"], queryFn: () => api<CloudAccount[]>("/cloud-accounts") });
  const connected = accounts.data ?? [];
  const healthy = connected.filter((account) => account.status === "connected" && account.enabled).length;

  return (
    <main className="page-enter mx-auto w-full max-w-[1400px] p-4 sm:p-6 lg:p-8" data-ui="dark-workspace">
      <section className="panel p-5 sm:p-8">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
          <div className="min-w-0 max-w-2xl">
            <p className="eyebrow">Workspace overview</p>
            <h1 className="mt-3 text-2xl font-bold tracking-[-0.03em] sm:text-3xl">Your cloud, ready when you are.</h1>
            <p className="mt-3 text-sm leading-6 text-[var(--muted)]">
              Connect and sync supported storage, then move from account to file without losing context.
            </p>
          </div>

          <div className="surface-card w-full shrink-0 rounded-xl p-4 sm:p-5 lg:w-56">
            <p className="text-sm text-[var(--muted)]">Connected accounts</p>
            {accounts.isPending ? (
              <div className="skeleton mt-3 h-9 w-16" />
            ) : (
              <p className="numeric mt-2 text-3xl font-bold tracking-tight">{connected.length}</p>
            )}
            <p className="mt-2 flex items-center gap-2 text-xs text-[var(--muted)]">
              <span className="status-dot" data-state={healthy > 0 ? undefined : "disabled"} />
              {healthy} active
            </p>
          </div>
        </div>
      </section>

      {accounts.isError && (
        <p className="error-banner mt-4" role="alert">
          {accounts.error.message}
        </p>
      )}

      {!accounts.isPending && !accounts.isError && connected.length === 0 && (
        <div className="mt-4">
          <EmptyAccounts />
        </div>
      )}

      {connected.length > 0 && (
        <section className="mt-4 sm:mt-6" aria-labelledby="provider-summary">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 id="provider-summary" className="text-base font-semibold">
              Connected providers
            </h2>
            <Link href="/accounts" className="text-sm font-semibold text-[var(--ink)] underline underline-offset-4 hover:text-[var(--muted-strong)]">
              Manage accounts
            </Link>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {connected.map((account, index) => (
              <article
                key={account.id}
                className="surface-card interactive-card stagger-card rounded-xl p-4 sm:p-5"
                style={{ "--stagger": index } as React.CSSProperties}
              >
                <div className="flex items-start justify-between gap-3">
                  <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg border border-[var(--line)] bg-[var(--surface-2)] text-sm font-bold text-[var(--ink)]">
                    M
                  </span>
                  <span className="status-pill">
                    <span className="status-dot" data-state={account.status === "connected" && account.enabled ? undefined : "error"} />
                    {account.status.replaceAll("_", " ")}
                  </span>
                </div>
                <h3 className="mt-4 truncate text-base font-semibold">{account.display_name}</h3>
                <p className="mt-1 truncate text-sm text-[var(--muted)]">MEGA · {account.provider_account_id}</p>
              </article>
            ))}
          </div>
        </section>
      )}

      <section className="mt-4 grid gap-3 sm:mt-6 lg:grid-cols-2" aria-label="Workspace actions">
        <div className="surface-card rounded-xl p-4 sm:p-6">
          <p className="eyebrow">Quick actions</p>
          <h2 className="mt-3 text-base font-semibold">Move through your workspace</h2>
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <QuickLink href="/files" icon="folder" title="Browse files" copy="Search the latest index" />
            <QuickLink href="/library" icon="media" title="Open library" copy="Find favorites and resume playback" />
            <QuickLink href="/downloads" icon="download" title="Offline copies" copy="Review and manage saved media" />
            <QuickLink href="/accounts" icon="accounts" title="Manage accounts" copy="Connect, test, or disconnect" />
          </div>
        </div>

        <div className="surface-card rounded-xl p-4 sm:p-6">
          <p className="eyebrow">Available today</p>
          <h2 className="mt-3 text-base font-semibold">Read-only by design</h2>
          <ul className="mt-4 space-y-2">
            {capabilities.map((capability) => (
              <li key={capability} className="flex items-center gap-3 text-sm text-[var(--muted-strong)]">
                <span className="grid h-7 w-7 shrink-0 place-items-center rounded-lg border border-[var(--line)] bg-[var(--surface-2)] text-[var(--ink)]">
                  <Icon name="check" size={14} />
                </span>
                <span className="min-w-0">{capability}</span>
              </li>
            ))}
          </ul>
        </div>
      </section>
    </main>
  );
}

function QuickLink({ href, icon, title, copy }: { href: string; icon: IconName; title: string; copy: string }) {
  return (
    <Link
      href={href}
      className="interactive-card flex min-h-[40px] flex-col rounded-lg border border-[var(--line)] bg-[var(--surface)] p-4"
    >
      <Icon name={icon} className="text-[var(--muted-strong)]" />
      <span className="mt-3 block truncate text-sm font-semibold">{title}</span>
      <span className="mt-1 block text-xs text-[var(--muted)]">{copy}</span>
    </Link>
  );
}
