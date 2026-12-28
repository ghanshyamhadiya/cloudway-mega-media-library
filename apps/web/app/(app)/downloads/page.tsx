"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { Icon } from "@/components/icons";
import { api, apiUrl, type CacheSummary } from "@/lib/api";
import { formatSize } from "@/lib/format";

type OfflineCopy = CacheSummary["entries"][number];

export default function DownloadsPage() {
  const cache = useQuery({
    queryKey: ["cache-summary"],
    queryFn: () => api<CacheSummary>("/cache"),
    refetchInterval: (query) => query.state.data?.entries.some((entry) => entry.filling) ? 2_000 : 15_000,
  });
  const offline = (cache.data?.entries ?? []).filter((entry) => entry.pinned)
    .sort((left, right) => left.name.localeCompare(right.name));
  const bytes = offline.reduce((sum, entry) => sum + entry.disk_bytes, 0);

  return (
    <main className="page-enter mx-auto w-full max-w-[1400px] p-4 sm:p-6 lg:p-8">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold sm:text-3xl">Downloads</h1>
          <p className="mt-2 text-sm text-[var(--muted)]">Manage offline copies stored on the Cloudway server.</p>
        </div>
        <Link href="/files" className="btn-primary">Browse files <Icon name="arrow" size={17} /></Link>
      </header>
      <section className="panel mt-6 p-4 sm:p-6" aria-labelledby="offline-heading" aria-busy={cache.isPending}>
        <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--line)] pb-3">
          <h2 id="offline-heading" className="font-semibold">Offline copies</h2>
          {cache.data && <p className="text-sm text-[var(--muted)]">{offline.length} saved · {formatSize(bytes)} on disk</p>}
        </div>
        {cache.isPending && <div className="skeleton skeleton-line mt-5 max-w-72" role="status"><span className="sr-only">Loading offline copies</span></div>}
        {cache.isError && <div className="mt-4 flex flex-wrap items-center gap-3" role="alert">
          <p>Could not refresh offline copies.</p>
          <button type="button" className="btn-secondary" onClick={() => void cache.refetch()}>Try again</button>
        </div>}
        {cache.isSuccess && offline.length === 0 && (
          <p className="py-6 text-sm text-[var(--muted)]">Choose Keep offline in the player to save a copy here.</p>
        )}
        {offline.length > 0 && (
          <ul className="divide-y divide-[var(--line)]">
            {offline.map((entry) => <OfflineRow key={entry.file_id} entry={entry} />)}
          </ul>
        )}
      </section>
      <p className="mt-4 text-sm text-[var(--muted)]">Your browser shows progress for files downloaded to this device.</p>
    </main>
  );
}

function OfflineRow({ entry }: { entry: OfflineCopy }) {
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (method: "POST" | "DELETE") => api(`/files/${entry.file_id}/cache/pin`, { method }),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["cache-summary"] }),
        queryClient.invalidateQueries({ queryKey: ["file-cache", entry.file_id] }),
      ]);
    },
  });
  const ready = entry.size_bytes > 0 && entry.cached_bytes >= entry.size_bytes;
  const status = ready ? "Ready" : entry.failed ? "Download interrupted"
    : entry.stalled_on_space ? "Waiting for storage" : entry.filling ? "Saving" : "Paused";
  return (
    <li className="offline-row py-4">
      <div className="min-w-0">
        <p className="wrap-anywhere font-medium">{entry.name}</p>
        <p className="mt-1 text-sm text-[var(--muted)]">{status} · {formatSize(entry.cached_bytes)} of {formatSize(entry.size_bytes)}</p>
        {!ready && entry.size_bytes > 0 && (
          <progress className="offline-progress mt-2" max={entry.size_bytes} value={entry.cached_bytes}
            aria-label={`Offline progress for ${entry.name}`} />
        )}
        {update.isError && <p role="alert" className="mt-2 text-sm text-[var(--danger)]">
          {update.variables === "DELETE" ? "Could not remove the offline copy." : "Could not resume the offline copy."}
        </p>}
      </div>
      <div className="flex flex-wrap gap-2">
        {ready && <a className="btn-secondary" href={apiUrl(`/files/${entry.file_id}/download`)}
          aria-label={`Download ${entry.name}`}>Download</a>}
        {!ready && !entry.filling && !entry.stalled_on_space && (
          <button type="button" className="btn-primary" disabled={update.isPending}
            onClick={() => update.mutate("POST")}>Resume saving</button>
        )}
        <button type="button" className="btn-secondary" disabled={update.isPending}
          aria-label={`Remove offline copy of ${entry.name}`}
          onClick={() => { if (window.confirm(`Remove the offline copy of ${entry.name}?`)) update.mutate("DELETE"); }}>
          {update.isPending && update.variables === "DELETE" ? "Removing…" : "Remove copy"}
        </button>
      </div>
    </li>
  );
}
