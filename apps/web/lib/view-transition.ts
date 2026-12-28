import { flushSync } from "react-dom";

type ViewTransition = {
  finished: Promise<void>;
  ready: Promise<void>;
  updateCallbackDone: Promise<void>;
};

type TransitionDocument = Document & {
  startViewTransition?: (callback: () => void) => ViewTransition;
};
let activeTransition: symbol | null = null;

export function prefersReducedMotion() {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Runs a state update inside a native view transition when the browser supports
 * one, and plainly otherwise.
 *
 * The update is flushed synchronously because the browser snapshots the DOM the
 * moment the callback returns; a deferred React render would be captured as
 * "no change" and nothing would animate.
 */
export function startViewTransition(
  update: () => void,
  scope: "route" | "morph" | "layout" = "route",
): Promise<void> {
  const doc = typeof document === "undefined" ? undefined : (document as TransitionDocument);
  if (!doc || typeof doc.startViewTransition !== "function" || prefersReducedMotion()) {
    update();
    return Promise.resolve();
  }
  const token = Symbol(scope);
  const clearScope = () => {
    if (activeTransition !== token) return;
    activeTransition = null;
    delete doc.documentElement.dataset.viewTransition;
  };
  try {
    // The scope tells CSS which animation to run. During a shared-element morph
    // the page-level crossfade is suppressed, otherwise the whole library would
    // dip while one tile expands.
    doc.documentElement.dataset.viewTransition = scope;
    activeTransition = token;
    const transition = doc.startViewTransition(() => flushSync(update));
    // `ready` rejects with InvalidStateError whenever the browser skips the
    // animation — a second transition starting, a duplicate
    // view-transition-name, a hidden tab. That rejection is separate from
    // `finished`, so leaving it unhandled surfaced as an unhandledRejection in
    // the console even though the update itself succeeded.
    transition.ready.catch(() => undefined);
    transition.updateCallbackDone.catch(() => undefined);
    return transition.finished.catch(() => undefined).finally(clearScope);
  } catch {
    // A transition already running (or an unsupported edge case) must never
    // cost the user the actual state change.
    clearScope();
    update();
    return Promise.resolve();
  }
}

/**
 * Tags an element as one half of a shared-element morph.
 *
 * Two elements may never hold the same name at once or the browser aborts the
 * transition, so callers clear the source as soon as the transition settles.
 */
export function tagMorph(element: HTMLElement | null, name: string | null) {
  if (!element) return;
  element.style.viewTransitionName = name ?? "";
}

export const PLAYER_MORPH = "player-morph";

/** Finds a library tile's poster so the player can morph back into it. */
export function findTilePoster(fileId: string): HTMLElement | null {
  if (typeof document === "undefined") return null;
  return document.querySelector<HTMLElement>(`[data-tile-id="${CSS.escape(fileId)}"] .card-media`);
}
