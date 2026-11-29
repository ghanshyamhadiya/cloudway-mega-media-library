import type { CloudAccount } from "@/lib/api";

export function needsReconnect(account: CloudAccount | undefined) {
  return Boolean(account && (!account.enabled || account.status === "reauth_required" ||
    account.last_error_code === "REAUTH_REQUIRED" || account.last_error_code === "AUTH_FAILED"));
}
