import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom does not implement PointerEvent, so pointer events dispatched in tests
// would otherwise arrive without coordinates or button information. MouseEvent
// already carries clientX/clientY/button, which is all the UI relies on.
if (typeof window !== "undefined" && typeof window.PointerEvent === "undefined") {
  class PointerEventPolyfill extends MouseEvent {
    readonly pointerId: number;
    readonly pointerType: string;
    readonly isPrimary: boolean;

    constructor(type: string, params: PointerEventInit = {}) {
      super(type, params);
      this.pointerId = params.pointerId ?? 0;
      this.pointerType = params.pointerType ?? "mouse";
      this.isPrimary = params.isPrimary ?? true;
    }
  }
  window.PointerEvent = PointerEventPolyfill as unknown as typeof PointerEvent;
}

for (const method of ["setPointerCapture", "releasePointerCapture", "hasPointerCapture"] as const) {
  if (typeof Element.prototype[method] === "undefined") {
    Object.defineProperty(Element.prototype, method, {
      configurable: true,
      writable: true,
      value: method === "hasPointerCapture" ? () => true : () => undefined,
    });
  }
}

// Node 25+ has its own experimental localStorage global. It shadows jsdom's and
// is undefined unless Node runs with --localstorage-file, so restore jsdom's.
const jsdomWindow = (globalThis as { jsdom?: { window: Window } }).jsdom?.window;
for (const name of ["localStorage", "sessionStorage"] as const) {
  if (jsdomWindow && !globalThis[name]) {
    Object.defineProperty(globalThis, name, {
      configurable: true,
      value: jsdomWindow[name],
    });
  }
}

afterEach(() => {
  cleanup();
});
