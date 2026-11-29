import Link from "next/link";
import { AppearanceSettings } from "@/components/appearance-settings";
import { Icon, type IconName } from "@/components/icons";

const security: Array<{ icon: IconName; title: string; copy: string; status: string }> = [
  { icon: "user", title: "Application session", copy: "Your workspace is available through the current authenticated browser session.", status: "Active" },
  { icon: "lock", title: "Provider sessions", copy: "MEGA passwords are discarded after authentication; only the resulting encrypted session is retained.", status: "Protected" },
  { icon: "shield", title: "Read-only access", copy: "The current file workflow lists, searches, streams, and downloads. Write operations are not exposed.", status: "Enforced" },
];

export default function SettingsPage() {
  return (
    <main className="page-enter mx-auto w-full max-w-[1400px] p-4 sm:p-6 lg:p-8">
      <header className="max-w-3xl">
        <p className="eyebrow">Workspace controls</p>
        <h1 className="mt-3 text-2xl font-bold tracking-[-0.03em] sm:text-3xl">Settings and security</h1>
        <p className="mt-3 text-sm leading-6 text-[var(--muted)]">
          A factual overview of active workspace behavior. Controls appear only when backed by a real capability.
        </p>
      </header>

      <div className="mt-6">
        <AppearanceSettings />
      </div>

      <section className="mt-4 grid gap-3 lg:grid-cols-3" aria-label="Security status">
        {security.map((item, index) => (
          <article
            key={item.title}
            className="surface-card stagger-card rounded-xl p-4 sm:p-6"
            style={{ "--stagger": index } as React.CSSProperties}
          >
            <div className="flex items-start justify-between gap-3">
              <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg border border-[var(--line)] bg-[var(--surface-2)] text-[var(--ink)]">
                <Icon name={item.icon} size={18} />
              </span>
              <span className="status-pill">
                <span className="status-dot" />
                {item.status}
              </span>
            </div>
            <h2 className="mt-4 text-base font-semibold">{item.title}</h2>
            <p className="mt-2 text-sm leading-6 text-[var(--muted)]">{item.copy}</p>
          </article>
        ))}
      </section>

      <section className="panel mt-4 p-5 sm:p-8">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-center lg:justify-between">
          <div className="min-w-0 max-w-2xl">
            <p className="eyebrow">Local configuration</p>
            <h2 className="mt-3 text-base font-semibold">Development environment</h2>
            <p className="mt-2 text-sm leading-6 text-[var(--muted)]">
              Cloudway uses the configured frontend API base URL and secure browser credentials for requests. Provider
              services and application secrets remain server-side; this interface does not display or edit them.
            </p>
          </div>
          <div className="flex w-full shrink-0 flex-col gap-2 min-[420px]:flex-row lg:w-auto lg:flex-col">
            <Link href="/accounts" className="btn-secondary">
              Manage accounts <Icon name="accounts" size={18} />
            </Link>
            <Link href="/files" className="btn-primary">
              Open file index <Icon name="arrow" size={18} />
            </Link>
          </div>
        </div>
      </section>

      <section className="surface-card mt-4 flex items-start gap-3 rounded-xl p-4 sm:p-6">
        <span className="mt-0.5 shrink-0 text-[var(--muted-strong)]">
          <Icon name="settings" size={18} />
        </span>
        <div className="min-w-0">
          <h2 className="text-base font-semibold">No placeholder preferences</h2>
          <p className="mt-1 text-sm leading-6 text-[var(--muted)]">
            Theme, notification, storage, and provider toggles are intentionally absent until their behavior is
            implemented end to end.
          </p>
        </div>
      </section>
    </main>
  );
}
