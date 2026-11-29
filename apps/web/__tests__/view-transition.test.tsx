import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { startViewTransition, tagMorph } from "@/lib/view-transition";
import { TransitionLink } from "@/components/transition-link";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

type Transition = { finished: Promise<void>; ready: Promise<void>; updateCallbackDone: Promise<void> };

function installTransitionApi(options: { abort?: boolean } = {}) {
  const calls: Array<() => void> = [];
  const start = vi.fn((callback: () => void): Transition => {
    calls.push(callback);
    callback();
    const rejection = options.abort
      ? Promise.reject(new DOMException("Transition was aborted", "InvalidStateError"))
      : Promise.resolve();
    return {
      finished: options.abort ? rejection : Promise.resolve(),
      ready: rejection,
      updateCallbackDone: Promise.resolve(),
    };
  });
  Object.defineProperty(document, "startViewTransition", { configurable: true, value: start });
  return { calls, start };
}

beforeEach(() => {
  push.mockReset();
  Reflect.deleteProperty(document, "startViewTransition");
  delete document.documentElement.dataset.viewTransition;
  window.matchMedia = vi.fn().mockReturnValue({ matches: false }) as unknown as typeof matchMedia;
});

afterEach(() => {
  Reflect.deleteProperty(document, "startViewTransition");
});

describe("startViewTransition", () => {
  it("runs the update inside a transition and marks the scope for CSS", async () => {
    const { start } = installTransitionApi();
    const update = vi.fn(() => {
      // The scope must already be set while the update runs, because CSS keys
      // the page-level animation off it.
      expect(document.documentElement.dataset.viewTransition).toBe("morph");
    });

    await startViewTransition(update, "morph");

    expect(start).toHaveBeenCalledTimes(1);
    expect(update).toHaveBeenCalledTimes(1);
    expect(document.documentElement.dataset.viewTransition).toBeUndefined();
  });

  it("still applies the update when the browser has no view transitions", async () => {
    const update = vi.fn();
    await startViewTransition(update);
    expect(update).toHaveBeenCalledTimes(1);
  });

  it("skips animation entirely when reduced motion is requested", async () => {
    const { start } = installTransitionApi();
    window.matchMedia = vi.fn().mockReturnValue({ matches: true }) as unknown as typeof matchMedia;
    const update = vi.fn();

    await startViewTransition(update);

    expect(update).toHaveBeenCalledTimes(1);
    expect(start).not.toHaveBeenCalled();
  });

  it("handles an aborted transition without an unhandled rejection", async () => {
    // The browser skips the animation and rejects `ready` separately from
    // `finished` whenever it aborts: a duplicate view-transition-name, a second
    // transition, a hidden tab. Leaving either unhandled crashed the console
    // with InvalidStateError even though the update itself had applied.
    const rejections: unknown[] = [];
    const onRejection = (event: PromiseRejectionEvent) => {
      rejections.push(event.reason);
      event.preventDefault();
    };
    window.addEventListener("unhandledrejection", onRejection);
    installTransitionApi({ abort: true });
    const update = vi.fn();

    await startViewTransition(update, "morph");
    await new Promise((resolve) => setTimeout(resolve, 10));
    window.removeEventListener("unhandledrejection", onRejection);

    expect(update).toHaveBeenCalledTimes(1);
    expect(rejections).toHaveLength(0);
    expect(document.documentElement.dataset.viewTransition).toBeUndefined();
  });

  it("applies the update even if starting a transition throws", async () => {
    Object.defineProperty(document, "startViewTransition", {
      configurable: true,
      value: () => {
        throw new Error("already running");
      },
    });
    const update = vi.fn();

    await startViewTransition(update);

    expect(update).toHaveBeenCalledTimes(1);
    expect(document.documentElement.dataset.viewTransition).toBeUndefined();
  });
});

describe("tagMorph", () => {
  it("sets and clears the shared name, and tolerates a missing element", () => {
    const element = document.createElement("div");
    tagMorph(element, "player-morph");
    expect(element.style.viewTransitionName).toBe("player-morph");
    tagMorph(element, null);
    expect(element.style.viewTransitionName).toBe("");
    expect(() => tagMorph(null, "player-morph")).not.toThrow();
  });
});

describe("TransitionLink", () => {
  it("navigates through a view transition on a plain click", async () => {
    installTransitionApi();
    render(<TransitionLink href="/library">Library</TransitionLink>);

    fireEvent.click(screen.getByRole("link", { name: "Library" }), { button: 0 });

    await waitFor(() => expect(push).toHaveBeenCalledWith("/library"));
  });

  it("leaves modifier clicks to the browser so new tabs still work", () => {
    installTransitionApi();
    render(<TransitionLink href="/library">Library</TransitionLink>);
    // jsdom cannot navigate, so stand in for the browser's default handling to
    // keep the assertion about our component rather than about jsdom.
    const swallow = (event: Event) => event.preventDefault();
    document.addEventListener("click", swallow);

    fireEvent.click(screen.getByRole("link", { name: "Library" }), { button: 0, metaKey: true });

    document.removeEventListener("click", swallow);
    expect(push).not.toHaveBeenCalled();
  });
});
