"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, type CloudAccount } from "@/lib/api";
import { syncActive, syncMessage, syncStatusKey, type LibrarySync } from "@/lib/library-sync";

const intervals = [
  [0, "Off"],
  [15, "Every 15 minutes"],
  [60, "Hourly"],
  [360, "Every 6 hours"],
  [1440, "Daily"],
  [10080, "Weekly"],
] as const;

export function SyncSchedule({ account, job }: { account: CloudAccount; job?: LibrarySync }) {
  const queryClient = useQueryClient();
  const schedule = useMutation({
    mutationFn: (minutes: number) =>
      api<LibrarySync>(`/cloud-accounts/${account.id}/sync-schedule`, {
        method: "PUT",
        body: JSON.stringify({ interval_minutes: minutes || null }),
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: syncStatusKey });
    },
  });
  const minutes = job?.interval_minutes ?? 0;
  return (
    <div className="mt-4 flex flex-wrap items-center gap-2 text-sm">
      <label className="flex flex-wrap items-center gap-2">
        Scheduled sync
        <select
          aria-label={`Scheduled sync for ${account.display_name}`}
          className="field w-auto"
          value={minutes}
          disabled={!job || syncActive(job) || schedule.isPending}
          onChange={(event) => schedule.mutate(Number(event.target.value))}
        >
          {intervals.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          {!intervals.some(([value]) => value === minutes) && (
            <option value={minutes}>Every {minutes} minutes</option>
          )}
        </select>
      </label>
      {job && syncActive(job) && <span role="status">{syncMessage(job)}</span>}
      {job?.next_sync_at && !syncActive(job) && account.enabled && (
        <span className="text-[var(--muted)]">Next due {new Date(job.next_sync_at).toLocaleString()}</span>
      )}
      {schedule.isError && <p role="alert">Could not save the sync schedule.</p>}
    </div>
  );
}
