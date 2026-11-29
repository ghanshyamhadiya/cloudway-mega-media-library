import Link from "next/link";
import { Icon, type IconName } from "@/components/icons";

const details: Array<{ icon: IconName; title: string; copy: string }> = [
  { icon: "shield", title: "Secure proxy", copy: "Each authorized file is proxied from its provider to your browser without buffering the full file in application memory." },
  { icon: "refresh", title: "Range aware", copy: "Supported byte-range requests enable media seeking and let your browser handle transfer behavior directly." },
  { icon: "download", title: "Resumable delivery", copy: "Cloudway accepts byte-range resume requests, while your browser controls save location, progress, and retry presentation." },
];

export default function DownloadsPage() {
  return (
    <main className="page-enter mx-auto w-full max-w-[1400px] p-4 sm:p-6 lg:p-8">
      <header className="max-w-3xl">
        <p className="eyebrow">Direct transfer</p>
        <h1 className="mt-3 text-2xl font-bold tracking-[-0.03em] sm:text-3xl">Browser-managed downloads</h1>
        <p className="mt-3 text-sm leading-6 text-[var(--muted)]">
          Cloudway streams individual authorized files directly to your browser. There is no background queue, bulk ZIP
          workflow, or fabricated history.
        </p>
      </header>

      <section className="panel mt-6 p-5 sm:p-8">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-center lg:justify-between">
          <div className="min-w-0 max-w-2xl">
            <span className="grid h-11 w-11 place-items-center rounded-lg border border-[var(--line)] bg-[var(--surface-2)] text-[var(--ink)]">
              <Icon name="download" size={22} />
            </span>
            <h2 className="mt-4 text-base font-semibold">Downloads begin from your file index</h2>
            <p className="mt-2 text-sm leading-6 text-[var(--muted)]">
              Choose Download beside an indexed file. The request stays tied to your active session and the selected
              connected account.
            </p>
          </div>
          <Link href="/files" className="btn-primary w-full sm:w-auto">
            Browse files <Icon name="arrow" size={18} />
          </Link>
        </div>
      </section>

      <section className="mt-4 grid gap-3 md:grid-cols-3" aria-label="Download architecture">
        {details.map((detail, index) => (
          <article
            key={detail.title}
            className="surface-card interactive-card stagger-card rounded-xl p-4 sm:p-6"
            style={{ "--stagger": index } as React.CSSProperties}
          >
            <Icon name={detail.icon} className="text-[var(--muted-strong)]" />
            <h2 className="mt-4 text-base font-semibold">{detail.title}</h2>
            <p className="mt-2 text-sm leading-6 text-[var(--muted)]">{detail.copy}</p>
          </article>
        ))}
      </section>

      <section className="surface-card mt-4 rounded-xl p-4 sm:p-6">
        <h2 className="text-base font-semibold">Keep Cloudway running</h2>
        <p className="mt-2 text-sm leading-6 text-[var(--muted)]">
          The API and MEGA container must stay active until a download completes. Byte-range resume is supported, but
          Cloudway does not maintain a server-side retry queue after the stack is stopped.
        </p>
      </section>
    </main>
  );
}
