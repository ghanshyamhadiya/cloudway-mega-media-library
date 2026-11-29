import Link from "next/link";
import { Icon } from "@/components/icons";

export function EmptyAccounts({ compact = false }: { compact?: boolean }) {
  return (
    <section
      className={`surface-card rounded-xl border-dashed text-center ${compact ? "p-6" : "p-6 sm:p-12"}`}
    >
      <div
        className="mx-auto grid h-12 w-12 place-items-center rounded-lg border border-[var(--line)] bg-[var(--surface-2)] text-[var(--muted-strong)]"
        aria-hidden="true"
      >
        <Icon name="cloud" size={22} />
      </div>
      <h2 className="mt-5 text-lg font-bold tracking-[-0.02em] sm:text-xl">No accounts connected</h2>
      <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-[var(--muted)]">
        Your workspace is secure and ready. Connect a supported provider to sync and browse its
        read-only file index.
      </p>
      {!compact && (
        <Link href="/accounts" className="btn-primary mt-6">
          Add cloud account <Icon name="arrow" size={18} />
        </Link>
      )}
    </section>
  );
}
