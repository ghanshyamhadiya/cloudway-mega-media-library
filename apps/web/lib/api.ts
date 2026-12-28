export type User = {
  id: string;
  email: string;
  display_name: string;
  created_at: string;
};

export type CloudAccount = {
  id: string;
  provider: string;
  display_name: string;
  provider_account_id: string;
  status: string;
  enabled: boolean;
  last_checked_at: string | null;
  last_error_code: string | null;
  last_error_message: string | null;
  created_at: string;
  updated_at: string;
  throughput_bytes_per_sec: number | null;
  throughput_sampled_at: string | null;
  capabilities: {
    check_connection: boolean;
    disconnect: boolean;
    list_root: boolean;
    download: boolean;
    streaming: boolean;
  };
};

export type IndexedItem = {
  id: string;
  account_id: string;
  account_display_name: string;
  provider: string;
  kind: "folder" | "file";
  name: string;
  path_display: string;
  parent_folder_id: string | null;
  mime_type: string | null;
  extension: string | null;
  size_bytes: number | null;
  media_type: "audio" | "video" | null;
  provider_modified_at: string | null;
  favorite?: boolean;
  progress_percent?: number | null;
};

export type IndexedItems = { items: IndexedItem[]; total: number; total_bytes?: number };
export type SubtitleTrack = {
  track_key: string;
  source: "embedded" | "sidecar";
  language: string | null;
  label: string;
  codec: string;
  text_based: boolean;
  available: boolean;
};
export type PlaybackProgress = {
  position_ms: number;
  duration_ms: number;
  completed: boolean;
  updated_at: string;
};
export type MediaDiagnostic = {
  format_name: string | null;
  duration_ms: number | null;
  width: number | null;
  height: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  bit_rate: number | null;
  frame_rate: number | null;
};
export type PlaybackDescriptor = {
  file_id: string;
  mode: "native" | "transcode" | "unsupported";
  seekable: boolean;
  provisional: boolean;
  diagnostic: MediaDiagnostic;
  subtitles: SubtitleTrack[];
  progress: PlaybackProgress | null;
};
export type PlaybackNeighbors = { previous: IndexedItem | null; next: IndexedItem | null };
export type CacheStatus = {
  file_id: string;
  size_bytes: number;
  cached_bytes: number;
  disk_bytes: number;
  /** Half-open [start, end) byte ranges already on local disk. */
  extents: [number, number][];
  pinned: boolean;
  filling: boolean;
  failed: boolean;
  stalled_on_space: boolean;
  throughput_bytes_per_second: number | null;
};
export type CacheSummary = {
  total_bytes: number;
  max_bytes: number;
  entries: (CacheStatus & { name: string })[];
};
export type SyncResult = {
  folders_seen: number;
  files_seen: number;
  folders_tombstoned: number;
  files_tombstoned: number;
};

type ApiErrorBody = { error?: { code?: string; message?: string; request_id?: string } };

const CONFIGURED_API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";

function resolvedApiUrl() {
  if (CONFIGURED_API_URL.startsWith("/")) return CONFIGURED_API_URL;
  if (typeof window === "undefined") return CONFIGURED_API_URL;
  try {
    const configured = new URL(CONFIGURED_API_URL);
    const browserHost = window.location.hostname;
    const configuredIsLocal = ["localhost", "127.0.0.1"].includes(configured.hostname);
    const browserIsLocal = ["localhost", "127.0.0.1"].includes(browserHost);
    if (configuredIsLocal && browserIsLocal) {
      configured.hostname = browserHost;
      return configured.toString().replace(/\/$/, "");
    }
  } catch {
    return CONFIGURED_API_URL;
  }
  return CONFIGURED_API_URL;
}

export const apiUrl = (path: string) => `${resolvedApiUrl()}${path}`;

export const thumbnailUrl = (item: IndexedItem) => apiUrl(
  `/files/${item.id}/thumbnail?size=large&v=${encodeURIComponent(`${item.size_bytes}-${item.provider_modified_at}-${item.path_display}`)}`,
);

function cookieValue(name: string): string | undefined {
  if (typeof document === "undefined") return undefined;
  const pair = document.cookie.split("; ").find((item) => item.startsWith(`${name}=`));
  if (!pair) return undefined;
  const separator = pair.indexOf("=");
  return decodeURIComponent(pair.slice(separator + 1));
}

/** Carries the API error code so callers can react to a specific failure,
 *  such as offering a reconnect when a provider session expires. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly code: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body) headers.set("Content-Type", "application/json");
  const method = init.method?.toUpperCase() ?? "GET";
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    const csrf = cookieValue("multi_csrf");
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  const response = await fetch(apiUrl(path), { ...init, headers, credentials: "include" });
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as ApiErrorBody;
    throw new ApiError(
      body.error?.message ?? "The request could not be completed.",
      body.error?.code ?? "REQUEST_FAILED",
      response.status,
    );
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const currentUser = () => api<User>("/auth/me");
