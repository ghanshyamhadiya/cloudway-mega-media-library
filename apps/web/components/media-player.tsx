"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { createPortal } from "react-dom";
import {
  api,
  ApiError,
  apiUrl,
  thumbnailUrl,
  CacheStatus,
  IndexedItem,
  PlaybackDescriptor,
  PlaybackNeighbors,
} from "@/lib/api";
import { formatRate, formatSize, formatTime } from "@/lib/format";
import { byteAt, cachedFractions, formatWait, planStart } from "@/lib/buffer-plan";
import { Icon, type IconName } from "@/components/icons";
import { startViewTransition } from "@/lib/view-transition";

export type PlaybackState = "loading" | "ready" | "error";
type ResumeChoice = "resume" | "restart" | null;
type LoadedSubtitle = { trackKey: string; label: string; language: string | null; url: string };
type FailureKind = "reauth" | "rate_limited" | "service" | "network" | "unknown";
type Failure = { kind: FailureKind; message: string };
/** Holds playback at ``target`` while the provider is too slow to play through.
 *  ``initialWait`` anchors the progress bar; the live estimate is re-derived
 *  from every cache poll. */
type StartGate = { phase: "choosing" | "waiting"; target: number; initialWait: number };

/** Turns an API error into the specific thing that went wrong, so the player
 *  can offer the matching action instead of a generic apology. */
function classifyFailure(error: unknown): Failure {
  const code = error instanceof ApiError ? error.code : "REQUEST_FAILED";
  const message =
    error instanceof Error ? error.message : "This media could not be loaded.";
  if (code === "REAUTH_REQUIRED" || code === "AUTH_FAILED") return { kind: "reauth", message };
  if (code === "RATE_LIMITED") return { kind: "rate_limited", message };
  if (
    code === "PROVIDER_UNAVAILABLE" ||
    code === "TRANSCODE_UNAVAILABLE" ||
    code === "PROVIDER_TIMEOUT"
  ) {
    return { kind: "service", message };
  }
  return { kind: "unknown", message };
}

const PROGRESS_SAVE_INTERVAL = 10_000;
const MAX_RECOVERY_ATTEMPTS = 3;
const TOAST_DURATION = 4000;
const CHROME_HIDE_DELAY = 2600;
// Stall detection counts one-second ticks where playback position never moves.
// A stream that goes quiet is nudged before it is treated as broken: one small
// backward seek re-issues the byte range and usually revives it.
const STALL_NUDGE_TICKS = 7;
const STALL_RECOVER_TICKS = 16;
const MIN_WINDOW_WIDTH = 360;
const WINDOW_MARGIN = 12;
// Clears the app header so the window lands in plain sight at the top of the
// page, with the navigation still reachable underneath it.
const APP_HEADER_HEIGHT = 64;
// Versioned: an earlier build saved a placement on every render, so those
// stale edge-pinned entries must not decide where the window opens.
const WINDOW_PLACEMENT_KEY = "cloudway-player-window-v2";

type Placement = { x: number; y: number; width: number };
type Viewport = { width: number; height: number };

function readViewport(): Viewport {
  if (typeof window === "undefined") return { width: 1280, height: 800 };
  return { width: window.innerWidth, height: window.innerHeight };
}

/** Keeps the window on screen whatever the ratio, size, or browser bounds. */
function clampPlacement(placement: Placement, ratio: number, viewport: Viewport): Placement {
  const maxWidth = Math.max(1, viewport.width - WINDOW_MARGIN * 2);
  const maxHeight = Math.max(160, viewport.height - WINDOW_MARGIN * 2);
  const width = Math.min(Math.max(placement.width, MIN_WINDOW_WIDTH), maxWidth, maxHeight * ratio);
  const height = width / ratio;
  // The upper bounds are floored at the margin so a window wider or taller than
  // the viewport still starts on screen rather than hanging off an edge.
  const maxX = Math.max(WINDOW_MARGIN, viewport.width - width - WINDOW_MARGIN);
  const maxY = Math.max(WINDOW_MARGIN, viewport.height - height - WINDOW_MARGIN);
  return {
    width,
    x: Math.min(Math.max(placement.x, WINDOW_MARGIN), maxX),
    y: Math.min(Math.max(placement.y, WINDOW_MARGIN), maxY),
  };
}

/** Top centre: playback starts where the eye already is, never at an edge. */
function defaultPlacement(ratio: number, viewport: Viewport): Placement {
  const width = Math.min(880, viewport.width - WINDOW_MARGIN * 2);
  return clampPlacement(
    {
      width,
      x: (viewport.width - width) / 2,
      y: WINDOW_MARGIN + APP_HEADER_HEIGHT,
    },
    ratio,
    viewport,
  );
}

function readPlacement(): Placement | null {
  try {
    const stored = window.localStorage.getItem(WINDOW_PLACEMENT_KEY);
    if (!stored) return null;
    const parsed = JSON.parse(stored) as Partial<Placement>;
    if ([parsed.x, parsed.y, parsed.width].some((value) => typeof value !== "number")) return null;
    return parsed as Placement;
  } catch {
    return null;
  }
}

const subscribeNever = () => () => undefined;

function readPopupCapability() {
  return (
    typeof document !== "undefined" &&
    document.pictureInPictureEnabled === true &&
    typeof HTMLVideoElement !== "undefined" &&
    typeof HTMLVideoElement.prototype.requestPictureInPicture === "function"
  );
}

export function MediaPlayer({
  item,
  state,
  attempt,
  onStateChange,
  onRetry,
  onClose,
  onNavigate,
}: {
  item: IndexedItem;
  state: PlaybackState;
  attempt: number;
  onStateChange: (state: PlaybackState) => void;
  onRetry: () => void;
  onClose: () => void;
  onNavigate: (item: IndexedItem) => void;
}) {
  const queryClient = useQueryClient();
  const mounted = useRef(true);
  const mediaRef = useRef<HTMLMediaElement | null>(null);
  const cardRef = useRef<HTMLElement | null>(null);
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const opener = useRef(typeof document === "undefined" ? null : document.activeElement as HTMLElement | null);
  const trackRef = useRef<HTMLDivElement | null>(null);
  const skipTimer = useRef<number | null>(null);
  const latestTime = useRef(0);
  const latestDuration = useRef(0);
  const hasStarted = useRef(false);
  const resumeIntent = useRef<ResumeChoice>(null);
  const recoverAt = useRef<number | null>(null);
  const recoveryAttempts = useRef(0);
  const stalledTicks = useRef(0);
  const sampledTime = useRef(-1);
  const toastTimer = useRef<number | null>(null);
  const hideTimer = useRef<number | null>(null);

  const descriptorQuery = useQuery({
    queryKey: ["playback", item.id],
    queryFn: () => api<PlaybackDescriptor>(`/files/${item.id}/playback`),
    refetchOnWindowFocus: false,
    // A provisional descriptor means the real probe is still running; poll
    // until it lands so the player can reconcile with the probed truth.
    refetchInterval: (query) => (query.state.data?.provisional ? 4000 : false),
  });
  const neighborsQuery = useQuery({
    queryKey: ["playback-neighbors", item.id],
    queryFn: () => api<PlaybackNeighbors>(`/files/${item.id}/neighbors`),
  });
  const descriptor = descriptorQuery.data;
  const native = descriptor?.mode === "native";
  const transcode = descriptor?.mode === "transcode";
  const unsupported = descriptor?.mode === "unsupported";
  const canSeek = native && descriptor.seekable;

  // Only ever mounted after a click, so reading the viewport here is safe.
  // Null means "not positioned by the user", which keeps the window centred as
  // the probed ratio changes its shape.
  const [viewport, setViewport] = useState<Viewport>(readViewport);
  const [placement, setPlacement] = useState<Placement | null>(readPlacement);
  const [dragging, setDragging] = useState(false);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [buffered, setBuffered] = useState(0);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [rate, setRate] = useState(1);
  const [fullscreen, setFullscreen] = useState(false);
  const [popup, setPopup] = useState(false);
  // Minimised to the corner: the same element as the theater, restyled, so the
  // picture keeps playing and the rest of the app is usable around it.
  const [docked, setDocked] = useState(false);
  const [popupBlocked, setPopupBlocked] = useState(false);
  const [scrubTime, setScrubTime] = useState<number | null>(null);
  const scrubbing = scrubTime !== null;
  const [hoverRatio, setHoverRatio] = useState<number | null>(null);
  const [skipHint, setSkipHint] = useState<{ seconds: number; id: number } | null>(null);
  const [metadataLoaded, setMetadataLoaded] = useState(false);
  const [playbackStarted, setPlaybackStarted] = useState(false);
  const [resumeChoice, setResumeChoice] = useState<ResumeChoice>(null);
  const [subtitleUrls, setSubtitleUrls] = useState<LoadedSubtitle[]>([]);
  const [selectedSubtitle, setSelectedSubtitle] = useState("off");
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [buffering, setBuffering] = useState(false);
  const [recovering, setRecovering] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  const [chromeVisible, setChromeVisible] = useState(true);
  const [activity, setActivity] = useState(0);
  const [saveError, setSaveError] = useState(false);
  const wasProvisional = useRef(false);
  const provisionalError = useRef(false);
  const [subtitleError, setSubtitleError] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [keyboardControls, setKeyboardControls] = useState(false);
  const [startGate, setStartGate] = useState<StartGate | null>(null);

  const popupCapable = useSyncExternalStore(subscribeNever, readPopupCapability, () => false);
  const isVideo = item.media_type === "video";
  const popupSupported = isVideo && popupCapable && !popupBlocked;
  const transcodeOperationId = useMemo(
    () =>
      typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? crypto.randomUUID()
        : `${item.id}-${attempt}`,
    [attempt, item.id],
  );
  const source = descriptor
    ? native
      ? `${apiUrl(`/files/${item.id}/stream`)}?attempt=${attempt}`
      : `${apiUrl(`/files/${item.id}/transcode`)}?attempt=${attempt}&operation_id=${encodeURIComponent(transcodeOperationId)}`
    : undefined;
  // Gate on playback having started, not on metadata: a progress row that only
  // appears on a later refetch must never pop the prompt over playing video,
  // while the prompt itself must survive metadata loading before a choice.
  const needsResumeChoice =
    native && Boolean(descriptor.progress) && resumeChoice === null && !playbackStarted;
  // Controls sit over the picture and fade out during playback, so the frame
  // itself is the whole surface rather than a panel bracketed by bars.
  const canAutoHide = isVideo && isPlaying && state === "ready" && !pinned && !scrubbing && !popup && !settingsOpen && !keyboardControls;
  const chromeShown = chromeVisible || !canAutoHide;
  // Audio keeps a short banner because there is no picture to preserve.
  const aspectRatio = !isVideo
    ? 2.6
    : descriptor?.diagnostic.width && descriptor.diagnostic.height
      ? descriptor.diagnostic.width / descriptor.diagnostic.height
      : 16 / 9;
  const progress = duration > 0 ? Math.min((scrubTime ?? currentTime) / duration, 1) : 0;
  const displayDuration = transcode
    ? (descriptor.diagnostic.duration_ms ?? 0) / 1000
    : duration;

  // The stored placement is kept raw and clamped during render, so a probed
  // ratio or a resized browser can never leave the window off screen.
  const box = useMemo(
    () =>
      clampPlacement(placement ?? defaultPlacement(aspectRatio, viewport), aspectRatio, viewport),
    [aspectRatio, placement, viewport],
  );

  useEffect(() => {
    const onResize = () => setViewport(readViewport());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  // Move focus to the window as it opens so it is obvious where playback went,
  // and so keyboard users are already inside the player's controls.
  useEffect(() => {
    cardRef.current?.focus({ preventScroll: true });
    mounted.current = true;
    const previousFocus = opener.current;
    return () => {
      mounted.current = false;
      if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true });
    };
  }, []);

  useEffect(() => {
    if (!isVideo || popup || docked) return;
    const previousFocus = opener.current;
    const overflow = document.body.style.overflow;
    const siblings = Array.from(document.body.children).filter(
      (node): node is HTMLElement => node instanceof HTMLElement && node !== overlayRef.current,
    );
    const inert = siblings.map((node) => node.hasAttribute("inert"));
    const hidden = siblings.map((node) => node.getAttribute("aria-hidden"));
    siblings.forEach((node) => { node.setAttribute("inert", ""); node.setAttribute("aria-hidden", "true"); });
    document.body.style.overflow = "hidden";
    cardRef.current?.focus({ preventScroll: true });
    return () => {
      siblings.forEach((node, index) => {
        if (!inert[index]) node.removeAttribute("inert");
        const value = hidden[index];
        if (value == null) node.removeAttribute("aria-hidden");
        else node.setAttribute("aria-hidden", value);
      });
      document.body.style.overflow = overflow;
      if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true });
    };
  }, [isVideo, popup, docked]);

  useEffect(() => {
    // Only a window the user actually moved or resized is worth restoring.
    if (isVideo || placement === null) return;
    try {
      window.localStorage.setItem(WINDOW_PLACEMENT_KEY, JSON.stringify(box));
    } catch {
      // A blocked storage quota must not interrupt playback.
    }
  }, [box, placement, isVideo]);

  const startDrag = useCallback(
    (event: React.PointerEvent, mode: "move" | "resize") => {
      if (event.button !== 0 || fullscreen || isVideo) return;
      event.preventDefault();
      const origin = box;
      const startX = event.clientX;
      const startY = event.clientY;
      const target = event.currentTarget;
      target.setPointerCapture(event.pointerId);
      setDragging(true);

      const onMove = (move: PointerEvent) => {
        const dx = move.clientX - startX;
        const dy = move.clientY - startY;
        setPlacement(
          clampPlacement(
            mode === "move"
              ? { ...origin, x: origin.x + dx, y: origin.y + dy }
              : { ...origin, width: origin.width + dx },
            aspectRatio,
            viewport,
          ),
        );
      };
      const onUp = () => {
        setDragging(false);
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    },
    [aspectRatio, box, fullscreen, viewport, isVideo],
  );

  useEffect(() => {
    if (descriptorQuery.isError) onStateChange("error");
    else if (descriptorQuery.isPending) onStateChange("loading");
    else if (descriptorQuery.data?.mode === "unsupported") onStateChange("ready");
  }, [descriptorQuery.data?.mode, descriptorQuery.isError, descriptorQuery.isPending, onStateChange]);

  useEffect(() => {
    if (!transcode) return;
    const heartbeat = () => {
      void Promise.resolve(
        api<void>(
          `/files/${item.id}/transcode/${encodeURIComponent(transcodeOperationId)}/heartbeat`,
          { method: "POST" },
        ),
      ).catch(() => undefined);
    };
    heartbeat();
    const interval = window.setInterval(heartbeat, 15_000);
    return () => {
      window.clearInterval(interval);
      void Promise.resolve(
        api<void>(
          `/files/${item.id}/transcode/${encodeURIComponent(transcodeOperationId)}/stop`,
          { method: "POST" },
        ),
      ).catch(() => undefined);
    };
  }, [item.id, transcode, transcodeOperationId]);

  // The API caches what this player streams. Registering as a viewer keeps
  // that cache alive while the player is open; releasing on close lets the
  // server delete it unless the file is kept offline. keepalive lets the
  // release survive the tab closing.
  useEffect(() => {
    void Promise.resolve(api<CacheStatus>(`/files/${item.id}/cache/open`, { method: "POST" })).catch(() => undefined);
    return () => {
      void Promise.resolve(
        api<void>(`/files/${item.id}/cache/release`, { method: "POST", keepalive: true }),
      ).catch(() => undefined);
    };
  }, [item.id]);

  const cacheQuery = useQuery({
    queryKey: ["file-cache", item.id],
    queryFn: () => api<CacheStatus>(`/files/${item.id}/cache`),
    // Native playback streams through the cache, so its status drives the
    // start plan, the buffering estimate and the cached marks on the timeline.
    enabled: settingsOpen || native,
    refetchInterval: (query) => {
      const status = query.state.data;
      if (startGate) return 2_000;
      return status && status.cached_bytes < status.size_bytes ? 5_000 : false;
    },
  });
  const sizeBytes = item.size_bytes ?? 0;
  // Metadata gives the exact duration; the probe covers the moments before it.
  const planDuration = duration > 0 ? duration : (descriptor?.diagnostic.duration_ms ?? 0) / 1000;
  const planFrom = useCallback(
    (target: number, status: CacheStatus | undefined, seconds = planDuration) =>
      planStart({
        sizeBytes,
        durationSeconds: seconds,
        playbackRate: rate,
        startSeconds: target,
        bytesPerSecond: status?.throughput_bytes_per_second ?? null,
        extents: status?.extents ?? [],
      }),
    [planDuration, rate, sizeBytes],
  );
  const prefetch = useCallback(
    (target: number, seconds = planDuration) => {
      if (!sizeBytes || seconds <= 0) return;
      const offset = Math.min(byteAt(target, sizeBytes, seconds), sizeBytes - 1);
      void Promise.resolve(
        api<CacheStatus>(`/files/${item.id}/cache/prefetch`, { method: "POST", body: JSON.stringify({ offset }) }),
      )
        .then((status) => queryClient.setQueryData(["file-cache", item.id], status))
        .catch(() => undefined);
    },
    [item.id, planDuration, queryClient, sizeBytes],
  );

  /**
   * Plays from ``target``, unless the provider is too slow to play through, in
   * which case the viewer gets an honest choice instead of a stuttering start.
   * Without a throughput figure it just plays: the stall watchdog is the net.
   */
  const startAt = useCallback(
    async (target: number) => {
      const media = mediaRef.current;
      if (!media) return;
      let status = queryClient.getQueryData<CacheStatus>(["file-cache", item.id]);
      if (native) {
        // Share the opening status request. A slow advisory lookup should
        // never hold up the first frame indefinitely.
        let timer: number | undefined;
        try {
          status = await Promise.race([
            queryClient.fetchQuery({
              queryKey: ["file-cache", item.id],
              queryFn: () => api<CacheStatus>(`/files/${item.id}/cache`),
              staleTime: 1_000,
              retry: false,
            }),
            new Promise<CacheStatus | undefined>((resolve) => {
              timer = window.setTimeout(() => resolve(status), 300);
            }),
          ]);
        } catch {
          // Planning is advisory; a failed status read must never block playback.
        } finally {
          window.clearTimeout(timer);
        }
      }
      if (!mounted.current || mediaRef.current !== media) return;
      // React has not committed setDuration yet during loadedmetadata.
      const seconds = latestDuration.current || planDuration;
      const plan = native ? planFrom(target, status, seconds) : ({ kind: "unknown" } as const);
      if (plan.kind === "wait" && mounted.current) {
        setStartGate({ phase: "choosing", target, initialWait: plan.waitSeconds });
        // Start filling from the right place while the viewer reads the choice.
        prefetch(target, seconds);
        return;
      }
      void media.play().catch(() => onStateChange("error"));
    },
    [item.id, native, onStateChange, planDuration, planFrom, prefetch, queryClient],
  );

  // The filler gives up after repeated provider failures. Measured on
  // 2026-09-23: after ~1.4 GB in one sitting MEGA answered every request for
  // that account with zero bytes, consistent with its free transfer quota. A
  // countdown would then be a lie, so the viewer is told and can retry.
  const fillerStopped = native && Boolean(cacheQuery.data?.failed);
  const gatePlan = startGate && cacheQuery.data ? planFrom(startGate.target, cacheQuery.data) : null;
  const gateWait = gatePlan?.kind === "wait" ? gatePlan.waitSeconds : startGate?.initialWait ?? 0;
  const gateReady = gatePlan?.kind === "ready";
  useEffect(() => {
    // One polling loop serves the timeline and the start gate. A missing
    // measurement is not permission to start unless the rest is on disk.
    if (!gateReady) return;
    const media = mediaRef.current;
    if (!media) return;
    void media.play().then(() => {
      if (mounted.current && mediaRef.current === media) setStartGate(null);
    }).catch(() => onStateChange("error"));
  }, [gateReady, onStateChange]);

  const startAnyway = useCallback(() => {
    setStartGate(null);
    void mediaRef.current?.play().catch(() => onStateChange("error"));
  }, [onStateChange]);

  const cachedSegments = useMemo(
    () => (native && cacheQuery.data ? cachedFractions(cacheQuery.data.extents, sizeBytes) : []),
    [cacheQuery.data, native, sizeBytes],
  );
  const [pinBusy, setPinBusy] = useState(false);
  const togglePin = useCallback(async () => {
    const pinned = cacheQuery.data?.pinned ?? false;
    setPinBusy(true);
    try {
      const status = await api<CacheStatus>(`/files/${item.id}/cache/pin`, { method: pinned ? "DELETE" : "POST" });
      queryClient.setQueryData(["file-cache", item.id], status);
    } catch {
      void cacheQuery.refetch();
    } finally {
      setPinBusy(false);
    }
  }, [cacheQuery, item.id, queryClient]);

  useEffect(() => {
    let disposed = false;
    const controller = new AbortController();
    const urls: string[] = [];
    const tracks = descriptor?.subtitles.filter((track) => track.text_based && track.available) ?? [];
    void Promise.allSettled(
      tracks.map(async (track) => {
        const response = await fetch(apiUrl(`/files/${item.id}/subtitles/${track.track_key}`), {
          credentials: "include",
          signal: controller.signal,
        });
        if (!response.ok) throw new Error("Subtitle track could not be loaded");
        const blob = await response.blob();
        if (disposed) throw new Error("Player closed");
        const url = URL.createObjectURL(blob);
        urls.push(url);
        return { trackKey: track.track_key, label: track.label, language: track.language, url };
      }),
    )
      .then((loaded) => {
        if (!disposed) {
          setSubtitleUrls(loaded.flatMap((result) => result.status === "fulfilled" ? [result.value] : []));
          setSubtitleError(loaded.some((result) => result.status === "rejected"));
        }
      })
      .catch(() => undefined);
    return () => {
      disposed = true;
      controller.abort();
      urls.forEach((url) => URL.revokeObjectURL(url));
    };
  }, [descriptor?.subtitles, item.id]);

  useEffect(() => {
    const video = mediaRef.current;
    if (!(video instanceof HTMLVideoElement)) return;
    Array.from(video.textTracks).forEach((track, index) => {
      track.mode = subtitleUrls[index]?.trackKey === selectedSubtitle ? "showing" : "disabled";
    });
  }, [selectedSubtitle, subtitleUrls]);

  useEffect(() => {
    function onFullscreenChange() {
      setFullscreen(document.fullscreenElement === cardRef.current);
    }
    document.addEventListener("fullscreenchange", onFullscreenChange);
    return () => document.removeEventListener("fullscreenchange", onFullscreenChange);
  }, []);

  useEffect(
    () => () => {
      if (skipTimer.current !== null) window.clearTimeout(skipTimer.current);
    },
    [],
  );

  useEffect(() => {
    const media = mediaRef.current;
    if (!(media instanceof HTMLVideoElement)) return;
    const enter = () => setPopup(true);
    const leave = () => setPopup(false);
    media.addEventListener("enterpictureinpicture", enter);
    media.addEventListener("leavepictureinpicture", leave);
    return () => {
      media.removeEventListener("enterpictureinpicture", enter);
      media.removeEventListener("leavepictureinpicture", leave);
    };
  }, [item.id, attempt, popupSupported, source]);

  const saveProgress = useCallback(
    async (completed = false) => {
      if (!native || !hasStarted.current) return;
      const body = JSON.stringify({
          position_ms: Math.max(0, Math.round(latestTime.current * 1000)),
          duration_ms: Math.max(0, Math.round(latestDuration.current * 1000)),
          completed,
      });
      const controller = new AbortController();
      const timeout = window.setTimeout(() => controller.abort(), 5000);
      try {
        await api<void>(`/files/${item.id}/progress`, {
          method: "PUT", body, signal: controller.signal, keepalive: true,
        });
        if (mounted.current) setSaveError(false);
        await queryClient.invalidateQueries({ queryKey: ["playback", item.id], refetchType: "none" });
        void queryClient.invalidateQueries({ queryKey: ["library-files", "in-progress"] });
      } catch {
        if (mounted.current) setSaveError(true);
      } finally {
        window.clearTimeout(timeout);
      }
    },
    [item.id, native, queryClient],
  );

  useEffect(() => {
    if (!native) return;
    const timer = window.setInterval(() => {
      if (hasStarted.current && !mediaRef.current?.paused) void saveProgress(false);
    }, PROGRESS_SAVE_INTERVAL);
    return () => window.clearInterval(timer);
  }, [native, saveProgress]);

  const revealChrome = useCallback(() => {
    setChromeVisible(true);
    setActivity((value) => value + 1);
    if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
    hideTimer.current = null;
  }, []);

  useEffect(() => {
    if (!canAutoHide || !chromeVisible) return;
    hideTimer.current = window.setTimeout(() => setChromeVisible(false), CHROME_HIDE_DELAY);
    return () => {
      if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
    };
  }, [canAutoHide, chromeVisible, activity]);

  const showToast = useCallback((message: string) => {
    setToast(message);
    if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), TOAST_DURATION);
  }, []);

  useEffect(
    () => () => {
      if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    },
    [],
  );

  /** A media element only reports that playback broke, never why. Ask the API to
   *  read one byte: a provider failure names the cause, while a healthy read
   *  means the network dropped and the same position is worth retrying. */
  const diagnoseFailure = useCallback(async () => {
    const position = latestTime.current;
    try {
      await api<void>(`/files/${item.id}/stream/probe`);
    } catch (error) {
      setFailure(classifyFailure(error));
      setRecovering(false);
      onStateChange("error");
      return;
    }
    if (recoveryAttempts.current >= MAX_RECOVERY_ATTEMPTS) {
      setFailure({
        kind: "network",
        message: "The connection keeps dropping before the stream can continue.",
      });
      setRecovering(false);
      onStateChange("error");
      return;
    }
    // Re-request only from where playback stopped. The element reloads, but the
    // byte range starts at the saved position, so the video does not restart.
    recoveryAttempts.current += 1;
    recoverAt.current = canSeek ? position : null;
    setRecovering(true);
    setFailure(null);
    onStateChange("loading");
    onRetry();
  }, [canSeek, item.id, onRetry, onStateChange]);

  // A provisional descriptor started playback on a confirmed container header.
  // When the real probe lands, an unchanged mode must leave the running media
  // element alone; a different mode swaps the source and says so.
  useEffect(() => {
    if (!descriptor) return;
    if (descriptor.provisional) {
      wasProvisional.current = true;
      return;
    }
    if (!wasProvisional.current) return;
    wasProvisional.current = false;
    if (descriptor.mode !== "native") {
      provisionalError.current = false;
      const message =
        descriptor.mode === "transcode"
          ? "Switched to live conversion for this format"
          : "This format cannot be played in the browser";
      queueMicrotask(() => showToast(message));
      return;
    }
    // A media error held back while provisional can now be diagnosed for real.
    if (provisionalError.current) {
      provisionalError.current = false;
      queueMicrotask(() => void diagnoseFailure());
    }
  }, [descriptor, showToast, diagnoseFailure]);

  // A range stream can go quiet without ever firing an error: the element just
  // sits there. Nudge it back to life before declaring the playback broken.
  useEffect(() => {
    if (!isPlaying) return;
    const timer = window.setInterval(() => {
      const media = mediaRef.current;
      if (!media || media.paused || media.ended) return;
      if (media.currentTime !== sampledTime.current) {
        sampledTime.current = media.currentTime;
        stalledTicks.current = 0;
        return;
      }
      stalledTicks.current += 1;
      if (stalledTicks.current < STALL_NUDGE_TICKS) return;
      setBuffering(true);
      if (stalledTicks.current >= STALL_RECOVER_TICKS) {
        stalledTicks.current = 0;
        void diagnoseFailure();
        return;
      }
      if (stalledTicks.current > STALL_NUDGE_TICKS) return;
      // Seeking a hair backwards re-requests the range the stream died on.
      if (canSeek && Number.isFinite(media.duration)) {
        media.currentTime = Math.max(0, media.currentTime - 0.05);
      }
      void media.play().catch(() => undefined);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [canSeek, diagnoseFailure, isPlaying]);

  const closePlayer = useCallback(() => {
    void saveProgress(false);
    mediaRef.current?.pause();
    onClose();
  }, [onClose, saveProgress]);

  const navigate = useCallback(
    (next: IndexedItem | null) => {
      if (!next) return;
      void saveProgress(false);
      mediaRef.current?.pause();
      onNavigate(next);
    },
    [onNavigate, saveProgress],
  );

  const togglePlay = useCallback(() => {
    const media = mediaRef.current;
    if (!media || needsResumeChoice) return;
    if (media.paused) void media.play().catch(() => onStateChange("error"));
    else media.pause();
  }, [needsResumeChoice, onStateChange]);

  const seekBy = useCallback(
    (seconds: number) => {
      const media = mediaRef.current;
      if (!canSeek || !media || !Number.isFinite(media.duration)) return;
      media.currentTime = Math.min(Math.max(0, media.currentTime + seconds), media.duration);
      setSkipHint({ seconds, id: Date.now() });
      if (skipTimer.current !== null) window.clearTimeout(skipTimer.current);
      skipTimer.current = window.setTimeout(() => setSkipHint(null), 620);
    },
    [canSeek],
  );

  const toggleMute = useCallback(() => {
    const media = mediaRef.current;
    if (media) media.muted = !media.muted;
  }, []);

  const toggleFullscreen = useCallback(async () => {
    if (document.fullscreenElement) await document.exitFullscreen().catch(() => undefined);
    else await cardRef.current?.requestFullscreen().catch(() => undefined);
  }, []);

  /** Morphs between the full theater and the corner dock. */
  const setDock = useCallback((next: boolean) => {
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    void startViewTransition(() => setDocked(next), "morph");
  }, []);

  const togglePopup = useCallback(async () => {
    const media = mediaRef.current;
    if (!(media instanceof HTMLVideoElement)) return;
    try {
      if (document.pictureInPictureElement === media) await document.exitPictureInPicture();
      else {
        if (document.fullscreenElement) await document.exitFullscreen().catch(() => undefined);
        await media.requestPictureInPicture();
      }
    } catch {
      setPopupBlocked(true);
    }
  }, []);

  /** Leaves picture-in-picture and restores the full player. */
  const bringBack = useCallback(async () => {
    try {
      if (document.pictureInPictureElement) await document.exitPictureInPicture();
      setPopup(false);
    } catch {
      setPopupBlocked(true);
    }
  }, []);

  const chooseResume = useCallback(
    (choice: Exclude<ResumeChoice, null>) => {
      setResumeChoice(choice);
      setPlaybackStarted(true);
      resumeIntent.current = choice;
      const media = mediaRef.current;
      if (!media || !metadataLoaded) return;
      const target = choice === "resume" ? (descriptor?.progress?.position_ms ?? 0) / 1000 : 0;
      media.currentTime = target;
      hasStarted.current = true;
      resumeIntent.current = null;
      if (choice === "resume") showToast(`Resumed from ${formatTime(target)}`);
      void startAt(target);
    },
    [descriptor?.progress?.position_ms, metadataLoaded, showToast, startAt],
  );

  useEffect(() => {
    function handleKey(event: KeyboardEvent) {
      const target = event.target;
      if ((popup || docked) && target instanceof Node && !overlayRef.current?.contains(target)) return;
      if (event.key === "Tab" && isVideo && !popup && !docked) {
        setKeyboardControls(true);
        revealChrome();
        const controls = Array.from(cardRef.current?.querySelectorAll<HTMLElement>("button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled)") ?? [])
          .filter((node) => node.getClientRects().length > 0);
        const first = controls[0];
        const last = controls[controls.length - 1];
        if (event.shiftKey && (target === first || target === cardRef.current)) {
          event.preventDefault(); last?.focus();
        } else if (!event.shiftKey && target === last) {
          event.preventDefault(); first?.focus();
        }
        return;
      }
      if (event.key === "Escape" && settingsOpen) { setSettingsOpen(false); return; }
      if (event.key === "Escape" && !document.fullscreenElement) { void closePlayer(); return; }
      if (target instanceof HTMLInputElement || target instanceof HTMLSelectElement) return;
      if (target instanceof HTMLButtonElement && (event.key === " " || event.key === "Enter")) return;
      const key = event.key.toLowerCase();
      if (event.shiftKey && key === "p") {
        event.preventDefault();
        void navigate(neighborsQuery.data?.previous ?? null);
      } else if (event.shiftKey && key === "n") {
        event.preventDefault();
        void navigate(neighborsQuery.data?.next ?? null);
      } else if (event.key === "Escape" && !document.fullscreenElement) void closePlayer();
      else if (event.key === " " || key === "k") {
        event.preventDefault();
        togglePlay();
      } else if (canSeek && (event.key === "ArrowLeft" || key === "j")) {
        event.preventDefault();
        seekBy(-10);
      } else if (canSeek && (event.key === "ArrowRight" || key === "l")) {
        event.preventDefault();
        seekBy(10);
      } else if (key === "m") toggleMute();
      else if (key === "f") void toggleFullscreen();
      else if (key === "p") void togglePopup();
      else if (key === "i" && isVideo) setDock(!docked);
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [canSeek, closePlayer, navigate, neighborsQuery.data, seekBy, toggleFullscreen, toggleMute, togglePlay, togglePopup, isVideo, popup, docked, setDock, settingsOpen, revealChrome]);

  function seekToTime(seconds: number) {
    const media = mediaRef.current;
    if (!canSeek || !media || !Number.isFinite(media.duration)) return;
    media.currentTime = Math.min(Math.max(0, seconds), media.duration);
    setCurrentTime(media.currentTime);
  }

  function pointerRatio(clientX: number) {
    const rect = trackRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0) return 0;
    return Math.min(Math.max((clientX - rect.left) / rect.width, 0), 1);
  }

  const mediaProps = source ? {
    // Native playback starts through startAt once metadata lands, so it can be
    // held when the provider is too slow to play through. Live conversion
    // arrives in real time and keeps the browser's own autoplay.
    autoPlay: !native && !descriptor?.progress,
    crossOrigin: "use-credentials" as const,
    preload: "metadata" as const,
    src: source,
    onLoadStart: () => onStateChange("loading"),
    onWaiting: () => setBuffering(true),
    onStalled: () => setBuffering(true),
    onCanPlay: () => {
      setBuffering(false);
      onStateChange("ready");
    },
    onPlaying: () => {
      hasStarted.current = true;
      setPlaybackStarted(true);
      // Space, the play button or a system media key all count as choosing to
      // start now, so a held start never leaves its panel over running video.
      setStartGate(null);
      recoveryAttempts.current = 0;
      stalledTicks.current = 0;
      setBuffering(false);
      setRecovering(false);
      setFailure(null);
      setIsPlaying(true);
      onStateChange("ready");
    },
    onPause: () => {
      setIsPlaying(false);
      void saveProgress(false);
    },
    onEnded: () => {
      setIsPlaying(false);
      void saveProgress(true);
    },
    onLoadedMetadata: (event: React.SyntheticEvent<HTMLMediaElement>) => {
      const media = event.currentTarget;
      const nextDuration = Number.isFinite(media.duration) ? media.duration : 0;
      setDuration(nextDuration);
      latestDuration.current = nextDuration;
      setVolume(media.volume);
      setMuted(media.muted);
      setMetadataLoaded(true);
      media.playbackRate = rate;
      const recovery = recoverAt.current;
      if (recovery !== null) {
        recoverAt.current = null;
        media.currentTime = recovery;
        hasStarted.current = true;
        showToast(`Reconnected at ${formatTime(recovery)}`);
        void media.play().catch(() => onStateChange("error"));
        return;
      }
      const intent = resumeIntent.current;
      if (intent) {
        const target = intent === "resume" ? (descriptor?.progress?.position_ms ?? 0) / 1000 : 0;
        media.currentTime = target;
        hasStarted.current = true;
        resumeIntent.current = null;
        if (intent === "resume") showToast(`Resumed from ${formatTime(target)}`);
        void startAt(target);
      } else if (native && !descriptor?.progress) {
        hasStarted.current = true;
        void startAt(0);
      }
    },
    onTimeUpdate: (event: React.SyntheticEvent<HTMLMediaElement>) => {
      const next = event.currentTarget.currentTime;
      if (next !== latestTime.current && buffering) setBuffering(false);
      latestTime.current = next;
      setCurrentTime(next);
    },
    onProgress: (event: React.SyntheticEvent<HTMLMediaElement>) => {
      const media = event.currentTarget;
      if (media.buffered.length > 0 && Number.isFinite(media.duration) && media.duration > 0)
        setBuffered(media.buffered.end(media.buffered.length - 1) / media.duration);
    },
    onDurationChange: (event: React.SyntheticEvent<HTMLMediaElement>) => {
      const nextDuration = Number.isFinite(event.currentTarget.duration) ? event.currentTarget.duration : 0;
      latestDuration.current = nextDuration;
      setDuration(nextDuration);
    },
    onVolumeChange: (event: React.SyntheticEvent<HTMLMediaElement>) => {
      setVolume(event.currentTarget.volume);
      setMuted(event.currentTarget.muted);
    },
    onError: () => {
      // While the descriptor is provisional the element may be erroring on a
      // container the probe has not classified yet; wait for it to land.
      if (descriptor?.provisional) {
        provisionalError.current = true;
        setBuffering(true);
        return;
      }
      void diagnoseFailure();
    },
  } : null;

  // A measured estimate instead of a spinner of unknown length, when there is
  // enough data to make one; otherwise the browser's own buffered figure.
  const stallPlan = buffering && native ? planFrom(currentTime, cacheQuery.data) : null;
  const bufferingLabel = fillerStopped
    ? "Buffering · MEGA has stopped sending data for this account"
    : stallPlan?.kind === "wait"
      ? `Buffering · ${formatWait(stallPlan.waitSeconds)} for smooth playback at ${formatRate(stallPlan.bytesPerSecond)}`
      : `Buffering${buffered > 0 ? ` · ${Math.round(buffered * 100)}% loaded` : ""}`;

  const effectiveState: PlaybackState = descriptorQuery.isPending ? "loading" : descriptorQuery.isError ? "error" : state;
  // The descriptor call fails before any media element exists, so it never
  // reaches the probe. Without this the player fell back to generic copy even
  // though the API had already said exactly what was wrong.
  const effectiveFailure =
    failure ?? (descriptorQuery.isError ? classifyFailure(descriptorQuery.error) : null);
  const statusLabel = transcode
    ? "Live conversion · Not seekable"
    : effectiveState === "loading"
      ? "Preparing playback"
      : effectiveState === "error"
        ? "Playback issue"
        : isPlaying
          ? "Now playing"
          : "Paused";

  const windowStyle: React.CSSProperties | undefined = isVideo ? undefined : { left: box.x, top: box.y, width: box.width };

  return createPortal(
    <div
      ref={overlayRef}
      className={`player-overlay ${isVideo ? (popup ? "is-popup" : docked ? "is-dock" : "is-theater") : "is-audio"}`}
      role="dialog"
      aria-modal={isVideo && !popup && !docked}
      aria-label={`Playing ${item.name}`}
    >
      {isVideo && !popup && !docked && (
        <div className="player-backdrop" aria-hidden="true" />
      )}
      {(saveError || subtitleError || popupBlocked) && (
        <p role="status" className="pointer-events-auto absolute bottom-32 left-4 right-4 z-10 rounded-lg bg-black px-4 py-3 text-sm text-white">
          {saveError && "Watch progress could not be saved. Playback can continue. "}
          {subtitleError && "Some subtitles could not be loaded. Available tracks can still be selected."}
          {popupBlocked && "Popup playback is unavailable in this browser. You can keep watching here."}
        </p>
      )}
      <section
        ref={(node) => {
          cardRef.current = node;
        }}
        tabIndex={-1}
        className={`player-card ${isVideo ? "player-theater" : "player-window"} pointer-events-auto ${dragging ? "is-dragging" : ""}`}
        style={windowStyle}
      >
        <div
          className={`player-video relative overflow-hidden bg-black ${
            chromeShown ? "" : "player-immersive"
          }`}
          style={{ "--player-ratio": aspectRatio } as React.CSSProperties}
          onPointerMove={revealChrome}
          onPointerDown={() => setKeyboardControls(false)}
          onFocusCapture={revealChrome}
          onPointerLeave={() => canAutoHide && setChromeVisible(false)}
        >
          {/* Event props intentionally retain refs to the same media element across layout changes. */}
          {/* eslint-disable-next-line react-hooks/refs */}
          {mediaProps && !unsupported && (isVideo ? (
            <video key={`${item.id}-${attempt}`} ref={(node) => { mediaRef.current = node; }} {...mediaProps}
              poster={thumbnailUrl(item)} playsInline onClick={togglePlay}
              onDoubleClick={() => void toggleFullscreen()} className="absolute inset-0 h-full w-full object-contain">
              {subtitleUrls.map((track) => <track key={track.trackKey} kind="subtitles" src={track.url} srcLang={track.language ?? undefined} label={track.label} />)}
            </video>
          ) : (
            <div className="absolute inset-0 grid place-items-center">
              <div className="flex flex-col items-center gap-5">
                <span className={`grid h-24 w-24 place-items-center rounded-full border border-white/15 bg-white/[0.06] text-white/90 transition-transform duration-500 ${isPlaying ? "scale-105" : "scale-100"}`}>
                  <Icon name="media" size={38} />
                </span>
                <span className="flex h-6 items-end gap-1" aria-hidden="true">
                  {[0, 1, 2, 3, 4].map((bar) => <i key={bar} className={`player-eq ${isPlaying ? "is-active" : ""}`} style={{ animationDelay: `${bar * 110}ms` }} />)}
                </span>
              </div>
              <audio key={`${item.id}-${attempt}`} ref={(node) => { mediaRef.current = node; }} {...mediaProps} className="sr-only" />
            </div>
          ))}

          <div className="player-dock-line" aria-hidden="true">
            <span style={{ transform: `scaleX(${progress})` }} />
          </div>

          <div
            className={`player-scrim player-scrim-top ${chromeShown ? "is-visible" : ""} ${fullscreen || isVideo ? "" : "player-drag-handle"}`}
            onPointerEnter={() => setPinned(true)}
            onPointerLeave={() => setPinned(false)}
            onPointerDown={(event) => {
              if (event.target === event.currentTarget || event.currentTarget.contains(event.target as Node)) {
                const interactive = (event.target as HTMLElement).closest("button, a, input, select, label");
                if (!interactive) startDrag(event, "move");
              }
            }}
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <span className="player-status-dot" data-state={effectiveState} aria-hidden="true" />
              <div className="min-w-0">
                <h2 className="player-title truncate">
                  {item.name}
                </h2>
                <p className="player-optional-extra player-subtitle truncate">
                  {statusLabel}
                </p>
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <a
                href={apiUrl(`/files/${item.id}/download`)}
                className="player-glass-button player-optional-extra player-dock-hide hidden sm:grid"
                aria-label="Download"
                title="Download"
              >
                <Icon name="download" size={17} />
              </a>
              {isVideo && <GlassButton className="player-dock-hide" label="Minimize player" icon="dock" onClick={() => setDock(true)} />}
              {isVideo && <GlassButton className="player-dock-only" label="Expand player" icon="undock" onClick={() => setDock(false)} />}
              <GlassButton label="Close" icon="close" onClick={() => void closePlayer()} />
            </div>
          </div>

          {needsResumeChoice && effectiveState !== "error" && (
            <div className="player-phase absolute inset-0 grid place-items-center p-6 text-center">
              <div>
                <h3 className="text-lg font-bold text-white">Continue watching?</h3>
                <p className="mt-2 text-sm text-white/65">Resume at {formatTime((descriptor.progress?.position_ms ?? 0) / 1000)}</p>
                <div className="mt-5 flex flex-wrap justify-center gap-2">
                  <button type="button" className="player-action" onClick={() => chooseResume("resume")}>Resume at {formatTime((descriptor.progress?.position_ms ?? 0) / 1000)}</button>
                  <button type="button" className="player-action-ghost" onClick={() => chooseResume("restart")}>Start over</button>
                </div>
              </div>
            </div>
          )}

          {unsupported && (
            <div className="player-phase absolute inset-0 grid place-items-center p-6 text-center" role="status">
              <div className="max-w-md">
                <Icon name="media" size={32} className="mx-auto text-white/70" />
                <h3 className="mt-4 text-lg font-bold text-white">Preview unavailable</h3>
                <p className="mt-2 text-sm leading-6 text-white/60">This file cannot be played in the browser. Download it to open it with a compatible app.</p>
                <a href={apiUrl(`/files/${item.id}/download`)} className="player-action mt-5"><Icon name="download" size={17} />Download</a>
              </div>
            </div>
          )}

          {startGate && effectiveState !== "error" && (
            <div className="player-phase absolute inset-0 grid place-items-center p-6 text-center">
              <div className="max-w-md">
                {startGate.phase === "choosing" ? (
                  <>
                    <p className="slate mb-3">Intermission</p>
                    <h3 className="text-lg font-bold text-white">This video will pause to buffer</h3>
                    <p className="mt-2 text-sm leading-6 text-white/65">
                      MEGA is sending about {formatRate(cacheQuery.data?.throughput_bytes_per_second ?? null)}, and this video plays at about {formatRate(planDuration > 0 ? sizeBytes / planDuration : null)}.
                      {" "}For smooth playback{startGate.target > 0 ? ` from ${formatTime(startGate.target)}` : ""}, wait {formatWait(gateWait)}.
                    </p>
                    <div className="mt-5 flex flex-wrap justify-center gap-2">
                      <button type="button" className="player-action" onClick={() => setStartGate({ ...startGate, phase: "waiting" })}>Wait for smooth playback</button>
                      <button type="button" className="player-action-ghost" onClick={startAnyway}>Start now</button>
                      {!cacheQuery.data?.pinned && (
                        <button type="button" className="player-action-ghost" disabled={pinBusy} onClick={() => { void togglePin(); setStartGate({ ...startGate, phase: "waiting" }); }}>Keep offline</button>
                      )}
                    </div>
                    <p className="mt-3 text-xs text-white/45">Start now plays straight away but will stop to buffer along the way.</p>
                  </>
                ) : (
                  <>
                    {!fillerStopped && <LeaderDial wait={gateWait} initial={startGate.initialWait} />}
                    <h3 className="text-lg font-bold text-white">Buffering for smooth playback</h3>
                    {!fillerStopped && (
                      <>
                        <p className="mt-2 text-sm text-white/65" role="status" aria-live="polite">
                          {formatWait(gateWait)} left · {formatRate(cacheQuery.data?.throughput_bytes_per_second ?? null)}
                        </p>
                        <div className="player-gate-progress mt-4" aria-hidden="true">
                          <span style={{ transform: `scaleX(${startGate.initialWait > 0 ? Math.min(Math.max(1 - gateWait / startGate.initialWait, 0), 1) : 0})` }} />
                        </div>
                      </>
                    )}
                    <p className="mt-3 text-xs text-white/45">
                      {cacheQuery.data?.pinned
                        ? "Saving to this computer. You can close the player; it keeps downloading."
                        : "Playback starts on its own when it can run without stopping."}
                    </p>
                    <div className="mt-5 flex flex-wrap justify-center gap-2">
                      <button type="button" className="player-action-ghost" onClick={startAnyway}>Start now</button>
                    </div>
                  </>
                )}
                {fillerStopped && (
                  <div role="alert" className="mt-4">
                    <p className="text-sm leading-6 text-amber-200">
                      MEGA has stopped sending data for this account. This often means its transfer quota is used up, which recovers over a few hours.
                    </p>
                    <button type="button" className="player-action mt-3" onClick={() => prefetch(startGate.target)}>Try again</button>
                  </div>
                )}
              </div>
            </div>
          )}

          {effectiveState === "ready" && !isPlaying && !popup && !needsResumeChoice && !startGate && !unsupported && (
            <button type="button" onClick={togglePlay} className="player-center-play absolute inset-0 grid place-items-center" aria-hidden="true" tabIndex={-1}>
              <span className="player-center-ring grid h-16 w-16 place-items-center rounded-full sm:h-20 sm:w-20"><Icon name="play" size={28} /></span>
            </button>
          )}

          {popup && (
            <div className="player-phase absolute inset-0 grid place-items-center px-6 text-center">
              <div>
                <span className="player-pulse mx-auto" aria-hidden="true"><Icon name="popup" size={26} /></span>
                <p className="mt-5 text-base font-bold text-white">Playing in a popup window</p>
                <p className="mt-1.5 text-xs text-white/60 sm:text-sm">Browse your library while you watch.</p>
                <button type="button" onClick={() => void bringBack()} className="player-action-ghost mt-5"><Icon name="expand" size={16} />Bring it back</button>
              </div>
            </div>
          )}

          {skipHint && <span key={skipHint.id} className={`player-skip ${skipHint.seconds > 0 ? "is-forward" : "is-back"}`} aria-hidden="true">{skipHint.seconds > 0 ? "+10s" : "−10s"}</span>}

          {/* Only becomes visible if buffering lasts past its CSS delay, so a
              momentary hiccup never flashes a spinner over the picture. */}
          {buffering && !recovering && !needsResumeChoice && !startGate && effectiveState !== "error" && (
            <div className="player-buffering" role="status" aria-live="polite">
              <span className="reel" aria-hidden="true" />
              <span>{bufferingLabel}</span>
            </div>
          )}

          {effectiveState === "loading" && !descriptor && (
            <div className="player-loader pointer-events-none absolute inset-0" aria-live="polite">
              <div className="relative flex h-full flex-col items-center justify-center px-6 text-center">
                <span className="reel reel-xl" aria-hidden="true" />
                <h3 className="mt-6 max-w-xl truncate text-base font-bold text-white sm:text-lg">{item.name}</h3>
                <p className="mt-1.5 text-xs font-medium text-white/55 sm:text-sm">{formatSize(item.size_bytes)} · {item.mime_type ?? "Media"} · Preparing playback</p>
                <span className="player-loadbar" aria-hidden="true" />
              </div>
            </div>
          )}

          {recovering && effectiveState !== "error" && (
            <div className="player-phase absolute inset-0 grid place-items-center p-6 text-center" role="status">
              <div>
                <span className="player-pulse mx-auto" aria-hidden="true"><Icon name="refresh" size={26} /></span>
                <p className="mt-5 text-sm font-semibold text-white">Connection dropped · resuming</p>
                <p className="mt-1.5 text-xs text-white/60">Picking the stream back up at {formatTime(currentTime)}.</p>
              </div>
            </div>
          )}

          {effectiveState === "error" && (
            <div className="player-phase absolute inset-0 grid place-items-center p-6 text-center" role="alert">
              <div className="max-w-md">
                <div className="mx-auto grid h-14 w-14 place-items-center rounded-xl border border-white/20 bg-white/[0.06] text-white">
                  <Icon
                    name={
                      effectiveFailure?.kind === "reauth"
                        ? "lock"
                        : effectiveFailure?.kind === "service"
                          ? "cloud"
                          : "media"
                    }
                    size={26}
                  />
                </div>
                <h3 className="mt-5 text-base font-bold text-white sm:text-lg">
                  {effectiveFailure?.kind === "reauth"
                    ? "Reconnect this account"
                    : effectiveFailure?.kind === "rate_limited"
                      ? "The provider is limiting requests"
                      : effectiveFailure?.kind === "service"
                        ? "The media service is not reachable"
                        : effectiveFailure?.kind === "network"
                          ? "The stream keeps dropping"
                          : "This media could not be loaded"}
                </h3>
                <p className="mt-2 text-sm leading-6 text-white/60">
                  {effectiveFailure?.kind === "reauth"
                    ? `${item.account_display_name} needs to be reconnected before it can stream again. Files on your other accounts keep playing.`
                    : effectiveFailure?.kind === "rate_limited"
                      ? "The provider is throttling this account. Waiting a moment before trying again usually clears it."
                      : effectiveFailure?.kind === "service"
                        ? "Cloudway reached the API but not the MEGA service that streams your files. It is usually the container being stopped; your library and progress are untouched."
                        : effectiveFailure?.kind === "network"
                          ? `Playback was resumed ${MAX_RECOVERY_ATTEMPTS} times without success. Your progress is saved, so retrying picks up where it stopped.`
                          : (effectiveFailure?.message ??
                            "Check the account connection and try again. Large files can need a few seconds before playback begins.")}
                </p>
                <div className="mt-5 flex flex-wrap justify-center gap-2">
                  {effectiveFailure?.kind === "reauth" && (
                    <a href="/accounts" className="player-action"><Icon name="refresh" size={17} />Reconnect account</a>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      recoveryAttempts.current = 0;
                      recoverAt.current = canSeek && latestTime.current > 0 ? latestTime.current : null;
                      setFailure(null);
                      // A descriptor failure is cached by the query client, so
                      // retrying has to refetch it, not just remount the media.
                      if (descriptorQuery.isError) void descriptorQuery.refetch();
                      onRetry();
                    }}
                    className={effectiveFailure?.kind === "reauth" ? "player-action-ghost" : "player-action"}
                  >
                    <Icon name="refresh" size={17} />Try again
                  </button>
                </div>
              </div>
            </div>
          )}

          {toast && (
            <div className="player-toast" role="status" aria-live="polite">{toast}</div>
          )}

        {descriptor && (
          <div
            className={`player-scrim player-scrim-bottom ${chromeShown ? "is-visible" : ""}`}
            onPointerEnter={() => setPinned(true)}
            onPointerLeave={() => setPinned(false)}
          >
              {canSeek && (
                <div ref={trackRef} className={`player-track-wrap ${scrubbing ? "is-active" : ""}`} onPointerMove={(event) => setHoverRatio(pointerRatio(event.clientX))} onPointerLeave={() => setHoverRatio(null)}>
                  <div className="player-track"><span className="player-buffer" style={{ transform: `scaleX(${buffered})` }} />{cachedSegments.map(([start, end]) => <span key={start} className="player-cached" data-testid="cached-segment" style={{ left: `${start * 100}%`, width: `${(end - start) * 100}%` }} />)}<span className="player-played" style={{ transform: `scaleX(${progress})` }} /><span className="player-thumb" style={{ left: `${progress * 100}%` }} /></div>
                  {hoverRatio !== null && duration > 0 && <span className="player-tooltip" style={{ left: `${hoverRatio * 100}%` }}>{formatTime(hoverRatio * duration)}</span>}
                  <input
                    aria-label="Seek" type="range" min={0} max={duration || 0} step="0.1"
                    value={Math.min(scrubTime ?? currentTime, duration || 0)}
                    onChange={(event) => {
                      const target = Number(event.currentTarget.value);
                      if (scrubbing) setScrubTime(target);
                      else seekToTime(target);
                    }}
                    onPointerDown={(event) => {
                      event.currentTarget.setPointerCapture(event.pointerId);
                      setScrubTime(currentTime);
                    }}
                    onPointerUp={(event) => {
                      if (scrubbing) seekToTime(Number(event.currentTarget.value));
                      setScrubTime(null);
                    }}
                    onPointerCancel={() => setScrubTime(null)}
                    onLostPointerCapture={() => setScrubTime(null)}
                    className="player-scrub"
                  />
                </div>
              )}
              {/* One nowrap row. Secondary controls drop out by container width
                  so the row can never wrap and be clipped by the frame, which
                  is what used to hide the fullscreen button. */}
              <div className="player-controls mt-2 gap-2">
                <div className="flex shrink-0 items-center gap-1.5">
                  {neighborsQuery.data?.previous && <GlassButton className="player-optional-nav" label={`Previous: ${neighborsQuery.data.previous.name}`} icon="previous" onClick={() => void navigate(neighborsQuery.data?.previous ?? null)} />}
                  {canSeek && <GlassButton className="player-optional-skip" label="Back 10 seconds" icon="rewind" onClick={() => seekBy(-10)} />}
                  {!unsupported && <GlassButton label={isPlaying ? "Pause" : "Play"} icon={isPlaying ? "pause" : "play"} onClick={togglePlay} primary />}
                  {canSeek && <GlassButton className="player-optional-skip" label="Forward 10 seconds" icon="forward" onClick={() => seekBy(10)} />}
                  {neighborsQuery.data?.next && <GlassButton className="player-optional-nav" label={`Next: ${neighborsQuery.data.next.name}`} icon="next" onClick={() => void navigate(neighborsQuery.data?.next ?? null)} />}
                </div>
                <div className="player-volume-group player-optional-volume flex shrink-0 items-center gap-1">
                  <GlassButton label={muted ? "Unmute" : "Mute"} icon={muted || volume === 0 ? "muted" : "volume"} onClick={toggleMute} />
                  <input aria-label="Volume" type="range" min={0} max={1} step="0.05" value={muted ? 0 : volume} onChange={(event) => { const next = Number(event.target.value); const media = mediaRef.current; if (media) { media.volume = next; media.muted = next === 0; } }} className="player-volume" style={{ "--fill": `${(muted ? 0 : volume) * 100}%` } as React.CSSProperties} />
                </div>
                <span className="numeric shrink-0 text-xs text-white/85">{formatTime(scrubTime ?? currentTime)}<span className="text-white/40"> / {formatTime(displayDuration)}</span></span>
                {transcode && <span className="player-mode-badge player-optional-extra">Live conversion · Not seekable</span>}
                <div className="ml-auto flex shrink-0 items-center gap-1.5">
                  {popupSupported && <GlassButton className="player-dock-hide" label={popup ? "Exit popup" : "Play in popup"} icon="popup" onClick={() => void togglePopup()} />}
                  <button type="button" className="player-glass-button player-dock-hide" aria-label="Player settings" aria-expanded={settingsOpen} onClick={() => setSettingsOpen((open) => !open)}><Icon name="settings" size={18} /></button>
                  <GlassButton className="player-dock-hide" label={fullscreen ? "Exit fullscreen" : "Fullscreen"} icon={fullscreen ? "minimize" : "expand"} onClick={() => void toggleFullscreen()} />
                </div>
              </div>
          </div>
        )}

          {settingsOpen && (
            <div className="player-settings" role="region" aria-label="Player settings">
              <div className="flex items-center justify-between"><strong>Playback</strong><GlassButton label="Close settings" icon="close" onClick={() => setSettingsOpen(false)} /></div>
              <label>Speed<select aria-label="Playback speed" value={rate} onChange={(event) => { const next = Number(event.target.value); setRate(next); if (mediaRef.current) mediaRef.current.playbackRate = next; }}>{[0.5, 0.75, 1, 1.25, 1.5, 2].map((value) => <option key={value} value={value}>{value === 1 ? "Normal" : `${value}×`}</option>)}</select></label>
              {isVideo && <label>Subtitles<select aria-label="Subtitles" value={selectedSubtitle} onChange={(event) => setSelectedSubtitle(event.target.value)}><option value="off">{subtitleUrls.length ? "Off" : "None available"}</option>{subtitleUrls.map((track) => <option key={track.trackKey} value={track.trackKey}>{track.label}</option>)}</select></label>}
              <label className="flex items-center justify-between gap-3">
                <span>
                  Keep offline
                  <span className="block text-xs text-white/50">
                    {cacheQuery.data
                      ? cacheQuery.data.pinned
                        ? cacheQuery.data.cached_bytes >= cacheQuery.data.size_bytes
                          ? "Saved on this computer"
                          : `Saving · ${formatSize(cacheQuery.data.cached_bytes)} of ${formatSize(cacheQuery.data.size_bytes)}`
                        : "Deleted when you close the player"
                      : "Save the whole file on this computer"}
                  </span>
                </span>
                <input type="checkbox" aria-label="Keep offline" checked={cacheQuery.data?.pinned ?? false} disabled={pinBusy || !cacheQuery.data} onChange={() => void togglePin()} />
              </label>
              <button type="button" className="player-action-ghost" aria-expanded={diagnosticsOpen} onClick={() => { setDiagnosticsOpen((open) => !open); setSettingsOpen(false); }}>Playback details</button>
              {(neighborsQuery.data?.previous || neighborsQuery.data?.next) && <div className="flex gap-2">
                <button type="button" className="player-action-ghost flex-1" disabled={!neighborsQuery.data?.previous} onClick={() => void navigate(neighborsQuery.data?.previous ?? null)}>Previous video</button>
                <button type="button" className="player-action-ghost flex-1" disabled={!neighborsQuery.data?.next} onClick={() => void navigate(neighborsQuery.data?.next ?? null)}>Next video</button>
              </div>}
              <p className="text-xs text-white/50">Space to pause · ← → to seek · Esc to close</p>
            </div>
          )}

          {/* Diagnostics float above the controls so they never push the frame
              out of shape or add another bar around the picture. */}
          {descriptor && diagnosticsOpen && (
            <div className="player-diagnostics">
              <dl>
                <div><dt>Mode</dt><dd>{descriptor.mode}</dd></div>
                <div><dt>Container</dt><dd>{descriptor.diagnostic.format_name ?? "Unknown"}</dd></div>
                <div><dt>Codecs</dt><dd>{[descriptor.diagnostic.video_codec, descriptor.diagnostic.audio_codec].filter(Boolean).join(" / ") || "Unknown"}</dd></div>
                <div><dt>Resolution</dt><dd>{descriptor.diagnostic.width && descriptor.diagnostic.height ? `${descriptor.diagnostic.width} × ${descriptor.diagnostic.height}` : "—"}</dd></div>
                <div><dt>FPS</dt><dd>{descriptor.diagnostic.frame_rate ?? "—"}</dd></div>
                <div><dt>Duration</dt><dd>{formatTime((descriptor.diagnostic.duration_ms ?? 0) / 1000)}</dd></div>
                <div><dt>Seekability</dt><dd>{descriptor.seekable ? "Seekable" : "Not seekable"}</dd></div>
                <div><dt>Subtitles</dt><dd>{descriptor.subtitles.length} ({descriptor.subtitles.filter((track) => track.text_based && track.available).length} available{descriptor.subtitles.some((track) => !track.text_based || !track.available) ? `; ${descriptor.subtitles.filter((track) => !track.text_based || !track.available).map((track) => track.label).join(", ")} unavailable` : ""})</dd></div>
              </dl>
            </div>
          )}
        </div>

        {!fullscreen && !isVideo && (
          <button
            type="button"
            aria-label="Resize player"
            title="Drag to resize"
            className="player-resize"
            onPointerDown={(event) => startDrag(event, "resize")}
          />
        )}
      </section>
    </div>, document.body
  );
}

/** The wait for smooth playback, drawn as a square frame: the time left in
 *  large numerals, and an outline that fills as the cache catches up. Purely
 *  visual; the countdown is also announced in text beside it. */
function LeaderDial({ wait, initial }: { wait: number; initial: number }) {
  const progress = initial > 0 ? Math.min(Math.max(1 - wait / initial, 0), 1) : 0;
  return (
    <div className="player-leader" aria-hidden="true">
      <svg className="leader-svg" viewBox="0 0 120 120">
        <rect className="leader-ring" x="2" y="2" width="116" height="116" />
        <rect className="leader-progress" x="2" y="2" width="116" height="116" pathLength={1} strokeDashoffset={1 - progress} />
      </svg>
      <span className="leader-number">{formatTime(wait)}</span>
    </div>
  );
}

function GlassButton({ label, icon, onClick, primary = false, className = "" }: { label: string; icon: IconName; onClick: () => void; primary?: boolean; className?: string }) {
  return <button type="button" aria-label={label} title={label} onClick={onClick} className={`player-glass-button${primary ? " is-primary" : ""}${className ? ` ${className}` : ""}`}><Icon key={icon} name={icon} size={primary ? 19 : 17} /></button>;
}
