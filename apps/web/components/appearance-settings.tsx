"use client";

import { useSyncExternalStore } from "react";
import { ThemeToggle } from "@/components/theme-toggle";

type Density = "comfortable" | "compact";

const DENSITY_KEY = "cloudway-density";

// Same contract as the theme toggle: <html> is the source of truth because an
// inline script sets it before first paint, so nothing flashes on load.
const listeners = new Set<() => void>();

function subscribe(onChange: () => void) {
  listeners.add(onChange);
  return () => listeners.delete(onChange);
}

function getSnapshot(): Density {
  return document.documentElement.dataset.density === "compact" ? "compact" : "comfortable";
}

function applyDensity(density: Density) {
  document.documentElement.dataset.density = density;
  try {
    localStorage.setItem(DENSITY_KEY, density);
  } catch {
    // Private browsing can reject storage; the choice still applies this visit.
  }
  for (const listener of listeners) listener();
}

const options: Array<{ value: Density; label: string; hint: string }> = [
  { value: "comfortable", label: "Comfortable", hint: "Roomier spacing, easier to scan" },
  { value: "compact", label: "Compact", hint: "More on screen at once" },
];

export function AppearanceSettings() {
  const density = useSyncExternalStore(subscribe, getSnapshot, () => "comfortable" as const);

  return (
    <section className="surface-card rounded-xl p-4 sm:p-6" aria-labelledby="appearance-heading">
      <h2 id="appearance-heading" className="text-base font-semibold">
        Appearance
      </h2>
      <p className="mt-2 text-sm leading-6 text-[var(--muted)]">
        Applies to this browser only and takes effect immediately.
      </p>

      <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--line)] pt-4">
        <div className="min-w-0">
          <p className="text-sm font-semibold">Theme</p>
          <p className="text-xs text-[var(--muted)]">Light or dark surfaces</p>
        </div>
        <ThemeToggle />
      </div>

      <div className="mt-4 border-t border-[var(--line)] pt-4">
        <p className="text-sm font-semibold">Density</p>
        <p className="text-xs text-[var(--muted)]">Spacing throughout the workspace</p>
        <div className="segment mt-3 w-fit" role="group" aria-label="Interface density">
          {options.map((option) => (
            <button
              key={option.value}
              type="button"
              aria-pressed={density === option.value}
              title={option.hint}
              onClick={() => applyDensity(option.value)}
            >
              {option.label}
            </button>
          ))}
        </div>
      </div>
    </section>
  );
}
