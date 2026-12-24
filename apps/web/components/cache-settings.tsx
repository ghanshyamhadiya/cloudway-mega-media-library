"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type CacheStatus } from "@/lib/api";
import { formatSize } from "@/lib/format";

type CacheSummary = { total_bytes: number; max_bytes: number; entries: CacheStatus[] };

export function CacheSettings() {
  const client = useQueryClient();
  const summary = useQuery({
    queryKey: ["cache-summary"],
    queryFn: () => api<CacheSummary>("/cache"),
    refetchInterval: 15_000,
  });
  const clear = useMutation({
    mutationFn: () => api<void>("/cache", { method: "DELETE" }),
    onSuccess: async () => {
      await Promise.all(["file-cache", "cache-summary"].map((key) =>
        client.invalidateQueries({ queryKey: [key] }),
      ));
    },
  });
  const data = summary.data;
  const pinned = data?.entries.reduce((sum, entry) => sum + (entry.pinned ? entry.disk_bytes : 0), 0) ?? 0;
  return (
    <section aria-label="Media storage" className="panel mt-4 p-5 sm:p-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold">Media storage</h2>
          <p className="mt-1 text-sm text-[var(--muted)]">Your cached media on the Cloudway server. Clearing temporary files keeps offline copies.</p>
        </div>
        <button
          className="btn-secondary"
          disabled={!data?.entries.some((entry) => !entry.pinned) || clear.isPending}
          onClick={() => {
            if (window.confirm("Clear temporary files? This may interrupt playback. Offline copies will stay on disk.")) clear.mutate();
          }}
        >
          {clear.isPending ? "Clearing…" : "Clear temporary files"}
        </button>
      </div>
      {data && (
        <dl className="mt-5 grid grid-cols-2 gap-4 border-t border-[var(--line)] pt-4 sm:grid-cols-4">
          {([
            ["Your disk usage", data.total_bytes],
            ["Kept offline", pinned],
            ["Temporary", data.total_bytes - pinned],
            ["Shared cache limit", data.max_bytes],
          ] as const).map(([label, size]) => (
            <div key={label}>
              <dt className="text-sm text-[var(--muted)]">{label}</dt>
              <dd className="numeric mt-1 text-xl">{formatSize(size)}</dd>
            </div>
          ))}
        </dl>
      )}
      {summary.isPending && <p role="status" className="mt-4 text-sm">Checking storage…</p>}
      {(summary.isError || clear.isError) && (
        <p role="alert" className="mt-4 text-sm">{clear.isError ? "Could not clear temporary files." : "Could not refresh storage usage."}</p>
      )}
    </section>
  );
}
