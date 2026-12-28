"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, User } from "@/lib/api";
import { CloudwayMark, Icon } from "@/components/icons";
import { ThemeToggle } from "@/components/theme-toggle";

export function AuthForm({ mode }: { mode: "login" | "register" }) {
  const router = useRouter();
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const isRegister = mode === "register";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError("");
    const data = new FormData(event.currentTarget);
    const body = {
      email: String(data.get("email")),
      password: String(data.get("password")),
      ...(isRegister ? { display_name: String(data.get("displayName")) } : {}),
    };
    try {
      await api<User>(`/auth/${mode}`, { method: "POST", body: JSON.stringify(body) });
      router.push("/dashboard");
      router.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to continue.");
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="grid min-h-screen lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
      <div className="flex min-w-0 flex-col">
      <header className="site-header">
        <div className="mx-auto flex w-full max-w-[1200px] items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <Link
            href="/"
            className="flex min-h-10 min-w-0 items-center gap-2.5"
            aria-label="Cloudway home"
          >
            <CloudwayMark />
            <span className="wordmark truncate">Cloudway</span>
          </Link>
          <ThemeToggle />
        </div>
      </header>

      <div className="flex flex-1 items-start justify-center px-4 py-10 sm:items-center sm:px-6 sm:py-14">
        <div className="page-enter w-full max-w-md">
          <div className="panel rounded-xl p-5 sm:p-8">
            <p className="eyebrow">{isRegister ? "New workspace" : "Secure access"}</p>
            <h1 className="mt-4 text-4xl sm:text-5xl">
              {isRegister ? <>Create your <em>workspace</em></> : <>Welcome <em>back</em></>}
            </h1>
            <p className="mt-3 text-sm leading-6 text-[var(--muted)]">
              {isRegister
                ? "Create your private account. Cloud providers are connected only when you choose."
                : "Sign in to continue to your private cloud workspace."}
            </p>

            <form className="mt-7 space-y-5" onSubmit={submit}>
              {isRegister && <Field label="Display name" name="displayName" autoComplete="name" icon="user" />}
              <Field label="Email" name="email" type="email" autoComplete="email" icon="user" />
              <Field
                label="Password"
                name="password"
                type="password"
                autoComplete={isRegister ? "new-password" : "current-password"}
                hint={isRegister ? "Use at least 12 characters." : undefined}
                icon="lock"
              />
              {error && <p role="alert" className="error-banner text-sm">{error}</p>}
              <button disabled={pending} className="btn-primary w-full" aria-live="polite">
                {pending ? (
                  <>
                    <span className="reel" aria-hidden="true" />
                    Please wait…
                  </>
                ) : isRegister ? (
                  "Create account"
                ) : (
                  "Sign in"
                )}
              </button>
            </form>

            {(isRegister || process.env.NEXT_PUBLIC_REGISTRATION_OPEN !== "0") && (
              <>
                <div className="divider my-6" />
                <p className="text-sm text-[var(--muted)]">
                  {isRegister ? "Already registered?" : "New to Cloudway?"}{" "}
                  <Link
                    className="font-semibold text-[var(--ink)] underline decoration-[var(--line-strong)] underline-offset-4 hover:decoration-[var(--ink)]"
                    href={isRegister ? "/login" : "/register"}
                  >
                    {isRegister ? "Sign in" : "Create an account"}
                  </Link>
                </p>
              </>
            )}
          </div>

          <div className="surface-card mt-4 flex items-start gap-3 rounded-xl p-4">
            <Icon name="shield" size={18} className="mt-0.5 shrink-0 text-[var(--muted-strong)]" />
            <p className="min-w-0 text-xs leading-5 text-[var(--muted)]">
              Cloud provider credentials are encrypted at rest and are never exposed to the browser.
              Cloudway keeps a read-only metadata index of the accounts you connect.
            </p>
          </div>
        </div>
      </div>
      </div>

      <aside className="auth-stage" aria-hidden="true">
        <p className="auth-quote">Press play on your <em>whole cloud.</em></p>
        <p className="slate mt-6">Read-only · Encrypted · Yours</p>
      </aside>
    </main>
  );
}

function Field({
  label,
  name,
  type = "text",
  autoComplete,
  hint,
  icon,
}: {
  label: string;
  name: string;
  type?: string;
  autoComplete: string;
  hint?: string;
  icon: "user" | "lock";
}) {
  return (
    <label className="field-label">
      {label}
      <span className="relative mt-2 block">
        <Icon
          name={icon}
          size={18}
          className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-[var(--faint)]"
        />
        <input
          required
          name={name}
          type={type}
          autoComplete={autoComplete}
          minLength={type === "password" ? 12 : undefined}
          className="field-control field-control-icon font-normal"
        />
      </span>
      {hint && <span className="mt-1.5 block text-xs font-normal text-[var(--muted)]">{hint}</span>}
    </label>
  );
}
