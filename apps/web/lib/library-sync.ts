import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export type LibrarySync = {
  account_id: string;
  run_id: string | null;
  status: "idle" | "queued" | "running" | "retrying" | "succeeded" | "failed";
  attempt: number;
  files_seen: number;
  folders_seen: number;
  interval_minutes: number | null;
  run_after: string | null;
  next_sync_at: string | null;
  finished_at: string | null;
  error: string | null;
};

export const syncStatusKey = ["library-sync"] as const;

export function syncActive(job: LibrarySync) {
  return job.status === "queued" || job.status === "running" || job.status === "retrying";
}

export function useLibrarySync(enabled: boolean) {
  return useQuery({
    queryKey: syncStatusKey,
    queryFn: async () => {
      const jobs = await api<LibrarySync[]>("/cloud-accounts/sync-status");
      if (!Array.isArray(jobs)) throw new Error("Invalid sync status response");
      return jobs;
    },
    enabled,
    refetchInterval: (query) =>
      query.state.data?.some(syncActive) ? 2_000 : 15_000,
  });
}

export function syncMessage(job: LibrarySync) {
  const counts = `${job.files_seen} files, ${job.folders_seen} folders`;
  switch (job.status) {
    case "queued": return "Queued";
    case "running": return `Scanning · ${counts}`;
    case "retrying": return job.run_after
      ? `Attempt ${job.attempt} failed. Retry at ${new Date(job.run_after).toLocaleTimeString()}.`
      : "Waiting to retry";
    case "succeeded": return `Sync complete · ${counts}`;
    case "failed": return job.error ?? "Sync failed";
    case "idle": return "No sync yet";
  }
}
