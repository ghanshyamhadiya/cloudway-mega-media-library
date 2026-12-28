import Link from "next/link";
import { CloudwayMark, Icon, type IconName } from "@/components/icons";
import { ThemeToggle } from "@/components/theme-toggle";

const registrationOpen = process.env.NEXT_PUBLIC_REGISTRATION_OPEN !== "0";
const features: Array<{ icon: IconName; title: string; copy: string }> = [
  { icon: "refresh", title: "Index on demand", copy: "Sync MEGA metadata into a fast, read-only index whenever you need a fresh view." },
  { icon: "search", title: "Find without friction", copy: "Browse folders or search an entire connected account from one focused workspace." },
  { icon: "media", title: "Stream or download", copy: "Play supported audio and video, or securely proxy individual files to your browser." },
];

const steps: Array<{ step: string; title: string; copy: string }> = [
  registrationOpen
    ? { step: "01", title: "Create a workspace", copy: "Register an account to start connecting your cloud storage." }
    : { step: "01", title: "Sign in", copy: "Use the account provisioned by your workspace operator." },
  { step: "02", title: "Connect MEGA", copy: "Sign in once through the isolated MEGAcmd service. Credentials stay on the server." },
  { step: "03", title: "Sync and browse", copy: "Pull a read-only metadata index, then search, stream, and download files." },
];

export default function Home() {
  return (
    <main className="min-h-screen">
      <header className="site-header">
        <nav
          className="mx-auto flex w-full max-w-[1200px] items-center justify-between gap-3 px-4 py-3 sm:px-6 sm:py-4"
          aria-label="Main navigation"
        >
          <Link href="/" className="flex min-h-10 min-w-0 items-center gap-2.5" aria-label="Cloudway home">
            <CloudwayMark />
            <span className="wordmark truncate">Cloudway</span>
          </Link>
          <div className="flex items-center gap-2">
            <ThemeToggle />
            <Link className="btn-secondary" href="/login">Sign in</Link>
            {registrationOpen && <Link className="btn-primary hidden sm:inline-flex" href="/register">Create workspace</Link>}
          </div>
        </nav>
      </header>

      <section className="hero">
        <div className="mx-auto w-full max-w-[1200px] px-4 pb-14 pt-16 sm:px-6 sm:pb-20 sm:pt-24 lg:pt-28">
          <div className="max-w-5xl">
            <span className="hero-line status-pill" style={{ "--n": 0 } as React.CSSProperties}>
              <span className="status-dot" /> MEGA connection available
            </span>
            <h1 className="hero-title mt-7" aria-label="Your cloud files, ready to play.">
              <span className="hero-line block" style={{ "--n": 1 } as React.CSSProperties}>Your cloud files,</span>
              <span className="hero-line block" style={{ "--n": 2 } as React.CSSProperties}><em>ready to play.</em></span>
            </h1>
            <p className="hero-line mt-7 max-w-xl text-base leading-7 text-[var(--muted)]" style={{ "--n": 3 } as React.CSSProperties}>
              Connect MEGA, sync a private read-only index, then browse, search, stream, and download
              from a calm workspace built around your data.
            </p>
            <div className="hero-line mt-9 flex flex-col gap-3 min-[390px]:flex-row" style={{ "--n": 4 } as React.CSSProperties}>
              {registrationOpen && <Link className="btn-secondary px-6" href="/register">Create workspace</Link>}
              <Link className="btn-primary px-6" href="/login">Open your workspace <Icon name="arrow" size={18} /></Link>
            </div>
            <p className="hero-line mt-5 text-sm text-[var(--muted)]" style={{ "--n": 5 } as React.CSSProperties}>
              TeraBox integration is not yet available. No provider is connected automatically.
            </p>
          </div>

          <figure className="hero-line mt-16" style={{ "--n": 6 } as React.CSSProperties} aria-label="Product preview">
            <div className="screen">
              <span className="screen-play" aria-hidden="true"><Icon name="play" size={26} /></span>
              <div className="screen-bar">
                <div className="flex items-center justify-between gap-3 font-mono text-[0.6875rem] tracking-wide text-[#e4e4e4]/80">
                  <span className="numeric">00:42:17</span>
                  <span className="numeric text-[#e4e4e4]/50">01:58:03</span>
                </div>
                <div className="screen-track" aria-hidden="true">
                  <span className="screen-cached" />
                  <span className="screen-played" />
                </div>
                <div className="screen-legend">
                  <span><i style={{ background: "var(--lamp-2)" }} />Played</span>
                  <span><i style={{ background: "var(--signal)" }} />Saved on this computer</span>
                </div>
              </div>
            </div>
            <figcaption className="slate mt-3">Illustration · white is what you have watched, the grey rule is already on disk</figcaption>
          </figure>
        </div>
      </section>

      <section aria-labelledby="capabilities-title">
        <div className="mx-auto w-full max-w-[1200px] px-4 py-16 sm:px-6 sm:py-24">
          <div className="max-w-2xl">
            <p className="eyebrow">Focused capabilities</p>
            <h2 id="capabilities-title" className="display mt-4 text-4xl sm:text-5xl">
              Everything needed for a <em>confident</em> read-only workflow.
            </h2>
          </div>
        </div>
        <div className="filmstrip" role="list">
          {features.map((feature, index) => (
            <article key={feature.title} className="frame stagger-card" role="listitem" style={{ "--stagger": index } as React.CSSProperties}>
              <div className="mx-auto w-full max-w-[400px]">
                <div className="flex items-start justify-between">
                  <span className="frame-number numeric" aria-hidden="true">0{index + 1}</span>
                  <span className="grid h-10 w-10 place-items-center rounded-md border border-[var(--line-strong)] text-[var(--lamp)]">
                    <Icon name={feature.icon} size={18} />
                  </span>
                </div>
                <h3 className="mt-6 text-lg font-semibold">{feature.title}</h3>
                <p className="mt-2 text-sm leading-6 text-[var(--muted)]">{feature.copy}</p>
              </div>
            </article>
          ))}
        </div>
      </section>

      <section aria-labelledby="how-title">
        <div className="mx-auto w-full max-w-[1200px] px-4 py-16 sm:px-6 sm:py-24">
          <div className="max-w-2xl">
            <p className="eyebrow">How it works</p>
            <h2 id="how-title" className="display mt-4 text-4xl sm:text-5xl">Three steps, <em>no surprises.</em></h2>
          </div>
          <ol className="credits mt-10">
            {steps.map((item) => (
              <li key={item.step} className="credit">
                <span className="credit-number numeric">{item.step}</span>
                <h3 className="text-lg font-semibold">{item.title}</h3>
                <p className="col-span-2 text-sm leading-6 text-[var(--muted)] md:col-span-1">{item.copy}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section className="border-y border-[var(--line)]" aria-labelledby="trust-title">
        <div className="mx-auto grid w-full max-w-[1200px] gap-px bg-[var(--line)] lg:grid-cols-2">
          <div className="bg-[var(--canvas-subtle)] px-4 py-14 sm:px-8 sm:py-20">
            <span className="grid h-10 w-10 place-items-center rounded-md border border-[var(--line-strong)] text-[var(--lamp)]">
              <Icon name="shield" size={18} />
            </span>
            <h2 id="trust-title" className="display mt-6 text-3xl sm:text-4xl">
              Credentials stay on the <em>server.</em>
            </h2>
            <p className="mt-4 max-w-md text-sm leading-6 text-[var(--muted)]">
              MEGA credentials are encrypted at rest and are never exposed to the browser. Cloudway keeps
              only the resulting encrypted session, and disconnecting invalidates it. Access is read-only:
              nothing in your cloud storage is modified.
            </p>
          </div>
          <div className="flex flex-col justify-between gap-8 bg-[var(--canvas-subtle)] px-4 py-14 sm:px-8 sm:py-20">
            <div>
              <p className="eyebrow">Provider availability</p>
              <p className="mt-4 max-w-md text-sm leading-6 text-[var(--muted)]">
                Truthful integrations, clearly labeled. Only what actually works is listed as available.
              </p>
            </div>
            <ul className="divide-y divide-[var(--line)] border-y border-[var(--line)]">
              <li className="flex min-h-12 items-center justify-between gap-3 py-3">
                <span className="min-w-0 truncate text-sm font-semibold">MEGA</span>
                <span className="status-pill shrink-0"><span className="status-dot" /> Supported</span>
              </li>
              <li className="flex min-h-12 items-center justify-between gap-3 py-3">
                <span className="min-w-0 truncate text-sm font-semibold text-[var(--muted)]">TeraBox</span>
                <span className="status-pill shrink-0"><span className="status-dot" data-state="disabled" /> Planned</span>
              </li>
            </ul>
          </div>
        </div>
      </section>

      <section className="relative border-t border-[var(--line)]">
        <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-8 px-4 py-20 sm:px-6 sm:py-28 lg:flex-row lg:items-end lg:justify-between">
          <div className="max-w-2xl">
            <h2 className="display text-5xl sm:text-6xl">Ready when <em>you are.</em></h2>
            <p className="mt-5 max-w-md text-sm leading-6 text-[var(--muted)]">
              Connect MEGA and browse your read-only library in one workspace.
            </p>
          </div>
          <div className="flex flex-col gap-3 min-[390px]:flex-row">
            {registrationOpen && <Link className="btn-secondary px-6" href="/register">Create workspace</Link>}
            <Link className="btn-primary px-6" href="/login">Sign in <Icon name="arrow" size={18} /></Link>
          </div>
        </div>
      </section>

      <footer className="border-t border-[var(--line)]">
        <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-3 px-4 py-6 text-sm text-[var(--muted)] sm:flex-row sm:items-center sm:justify-between sm:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <CloudwayMark />
            <span className="wordmark truncate text-[var(--ink)]">Cloudway</span>
          </div>
          <p className="slate">Read-only access to the cloud storage you already use.</p>
        </div>
      </footer>
    </main>
  );
}
