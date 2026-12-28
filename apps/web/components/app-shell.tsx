"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, currentUser } from "@/lib/api";
import { CloudwayMark, Icon, type IconName } from "@/components/icons";
import { ThemeToggle } from "@/components/theme-toggle";
import { TransitionLink } from "@/components/transition-link";

const navigation: Array<{ label: string; mobileLabel: string; href: string; icon: IconName }> = [
  { label: "Dashboard", mobileLabel: "Home", href: "/dashboard", icon: "dashboard" },
  { label: "Cloud accounts", mobileLabel: "Accounts", href: "/accounts", icon: "accounts" },
  { label: "Library", mobileLabel: "Library", href: "/library", icon: "media" },
  { label: "All files", mobileLabel: "Files", href: "/files", icon: "folder" },
  { label: "Downloads", mobileLabel: "Downloads", href: "/downloads", icon: "download" },
  { label: "Settings", mobileLabel: "Settings", href: "/settings", icon: "settings" },
];
const mobilePaths = new Set(["/dashboard", "/library", "/files"]);

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const [logoutError, setLogoutError] = useState("");
  const [loggingOut, setLoggingOut] = useState(false);
  const more = useRef<HTMLDialogElement>(null);
  const user = useQuery({
    queryKey: ["me"],
    queryFn: currentUser,
    retry: (count, error) => !(error instanceof ApiError && error.status === 401) && count < 2,
  });
  const unauthorized = user.error instanceof ApiError && user.error.status === 401;

  useEffect(() => {
    if (unauthorized) router.replace("/login");
  }, [router, unauthorized]);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const desktop = window.matchMedia("(min-width: 1024px)");
    const closeOnDesktop = () => { if (desktop.matches) more.current?.close(); };
    desktop.addEventListener?.("change", closeOnDesktop);
    return () => desktop.removeEventListener?.("change", closeOnDesktop);
  }, []);

  async function logout() {
    setLoggingOut(true);
    setLogoutError("");
    try {
      await api<void>("/auth/logout", { method: "POST" });
      queryClient.clear();
      router.replace("/login");
      router.refresh();
    } catch (reason) {
      setLogoutError(reason instanceof Error ? reason.message : "Unable to sign out.");
      setLoggingOut(false);
    }
  }

  if (user.isPending) return <WorkspaceLoading message="Preparing your workspace…" />;
  if (unauthorized) return <WorkspaceLoading message="Returning to sign in…" />;
  if (!user.data) return (
    <main className="boot">
      <div className="boot-inner">
        <h1 className="text-xl font-semibold">Workspace unavailable</h1>
        <p className="boot-message">Check your connection and try again.</p>
        <button type="button" className="btn-primary mt-5" onClick={() => void user.refetch()}>
          Try again
        </button>
      </div>
    </main>
  );

  const current = navigation.find((item) => item.href === pathname) ?? navigation[0]!;
  const initials =
    user.data.display_name
      .trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase())
      .join("") || "CW";

  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[248px_minmax(0,1fr)]">
      <a href="#workspace-content" className="workspace-skip-link">Skip to content</a>
      <aside
        className="shell-rail fixed inset-y-0 left-0 z-30 hidden w-[248px] flex-col border-r border-[var(--line)] p-4 lg:flex"
        aria-label="Sidebar"
      >
        <Link
          href="/dashboard"
          className="flex min-h-11 items-center gap-2.5 px-1"
        >
          <CloudwayMark />
          <span className="wordmark">Cloudway</span>
        </Link>

        <nav className="mt-7 flex flex-col gap-0.5" aria-label="Workspace navigation">
          <p className="slate px-3 pb-2">Workspace</p>
          {navigation.map((item) => (
            <TransitionLink
              key={item.href}
              href={item.href}
              aria-current={pathname === item.href ? "page" : undefined}
              className="nav-link"
            >
              <Icon name={item.icon} size={18} />
              {item.label}
            </TransitionLink>
          ))}
        </nav>

        <div className="mt-auto">
          {logoutError && (
            <p className="mb-3 text-xs leading-5 text-[var(--danger)]" role="alert">
              {logoutError}
            </p>
          )}
          <div className="rounded-xl border border-[var(--line)] p-3">
            <div className="flex min-w-0 items-center gap-2.5">
              <span className="avatar h-8 w-8 shrink-0">
                {initials}
              </span>
              <div className="min-w-0">
                <p className="truncate text-[0.8125rem] font-semibold">
                  {user.data.display_name}
                </p>
                <p className="truncate text-[0.6875rem] text-[var(--muted)]">{user.data.email}</p>
              </div>
            </div>
            <button
              onClick={logout}
              disabled={loggingOut}
              className="btn-ghost mt-2 w-full justify-start px-2 text-[0.8125rem]"
            >
              <Icon name="logout" size={16} />
              {loggingOut ? "Signing out…" : "Sign out"}
            </button>
          </div>
        </div>
      </aside>

      <div className="min-w-0 pb-[calc(5rem+env(safe-area-inset-bottom))] lg:col-start-2 lg:pb-0">
        <header className="shell-bar sticky top-0 z-20 border-b border-[var(--line)] px-4 sm:px-6 lg:px-8">
          <div className="mx-auto flex min-h-16 max-w-[1400px] items-center justify-between gap-3">
            <Link
              href="/dashboard"
              className="flex min-h-11 items-center gap-2 lg:hidden"
            >
              <CloudwayMark />
              <span className="wordmark hidden min-[380px]:inline">Cloudway</span>
            </Link>
            <p className="shell-title min-w-0 flex-1 truncate lg:flex-none" key={current.href}>{current.label}</p>
            <div className="flex items-center gap-2">
              <ThemeToggle />
              <span
                className="avatar hidden h-9 w-9 lg:grid"
                title={user.data.display_name}
              >
                {initials}
              </span>
            </div>
          </div>
        </header>
        {logoutError && <p className="error-banner mx-4 mt-3 lg:hidden" role="alert">{logoutError}</p>}
        <div id="workspace-content" tabIndex={-1}>{children}</div>
      </div>

      <nav
        className="shell-bar fixed inset-x-0 bottom-0 z-30 grid grid-cols-4 border-t border-[var(--line)] pb-[env(safe-area-inset-bottom)] lg:hidden"
        aria-label="Mobile navigation"
      >
        {navigation.filter((item) => mobilePaths.has(item.href)).map((item) => (
          <TransitionLink
            key={item.href}
            href={item.href}
            aria-current={pathname === item.href ? "page" : undefined}
            className="tab-link"
          >
            <Icon name={item.icon} size={19} />
            <span className="truncate px-1">{item.mobileLabel}</span>
          </TransitionLink>
        ))}
        <button type="button" className="tab-link" aria-haspopup="dialog" aria-controls="workspace-more"
          data-active={!mobilePaths.has(current.href) || undefined}
          onClick={() => more.current?.showModal()}>
          <Icon name="menu" size={19} /><span>More</span>
        </button>
      </nav>
      <dialog id="workspace-more" className="workspace-more" ref={more} aria-labelledby="workspace-more-title"
        onClick={(event) => { if (event.target === event.currentTarget) more.current?.close(); }}>
        <section className="workspace-more-content">
          <div className="flex items-center justify-between gap-3">
            <h2 id="workspace-more-title" className="text-base font-semibold">Workspace menu</h2>
            <button type="button" className="btn-ghost" aria-label="Close menu" onClick={() => more.current?.close()}>
              <Icon name="close" size={20} />
            </button>
          </div>
          <nav aria-label="More workspace pages" className="mt-2 grid gap-1">
            {navigation.filter((item) => !mobilePaths.has(item.href)).map((item) => (
              <Link key={item.href} href={item.href} className="nav-link"
                aria-current={pathname === item.href ? "page" : undefined} onClick={() => more.current?.close()}>
                <Icon name={item.icon} size={18} />{item.label}
              </Link>
            ))}
          </nav>
          <div className="mt-3 border-t border-[var(--line)] pt-3">
            <p className="truncate px-3 text-sm text-[var(--muted)]">{user.data.display_name}</p>
            {logoutError && <p className="error-banner mt-2" role="alert">{logoutError}</p>}
            <button type="button" className="nav-link w-full" onClick={logout} disabled={loggingOut}>
              <Icon name="logout" size={18} />{loggingOut ? "Signing out…" : "Sign out"}
            </button>
          </div>
        </section>
      </dialog>
    </div>
  );
}

/** The one deliberately cinematic moment in the app: entering the workspace. */
function WorkspaceLoading({ message }: { message: string }) {
  return (
    <main className="boot" aria-live="polite" aria-busy="true">
      <div className="boot-inner">
        <span className="boot-mark">
          <CloudwayMark />
        </span>
        <h1 className="boot-word" aria-label="Cloudway">
          {"Cloudway".split("").map((letter, index) => (
            <span key={`${letter}-${index}`} style={{ animationDelay: `${140 + index * 45}ms` }}>
              {letter}
            </span>
          ))}
        </h1>
        <p className="boot-message">{message}</p>
        <span className="boot-bar" aria-hidden="true">
          <i />
        </span>
      </div>
    </main>
  );
}
