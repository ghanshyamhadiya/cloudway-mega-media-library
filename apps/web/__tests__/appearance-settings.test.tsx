import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { AppearanceSettings } from "@/components/appearance-settings";

describe("AppearanceSettings", () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.dataset.theme = "light";
    document.documentElement.dataset.density = "comfortable";
  });

  it("switches density on the document and remembers the choice", () => {
    render(<AppearanceSettings />);
    const compact = screen.getByRole("button", { name: "Compact" });
    const comfortable = screen.getByRole("button", { name: "Comfortable" });

    expect(comfortable).toHaveAttribute("aria-pressed", "true");
    expect(compact).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(compact);
    expect(document.documentElement.dataset.density).toBe("compact");
    expect(localStorage.getItem("cloudway-density")).toBe("compact");
    expect(screen.getByRole("button", { name: "Compact" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "Comfortable" }));
    expect(document.documentElement.dataset.density).toBe("comfortable");
    expect(localStorage.getItem("cloudway-density")).toBe("comfortable");
  });

  it("reflects the density already applied before hydration", () => {
    // The inline script in the root layout sets this before React runs, so the
    // control must read the document rather than assume a default.
    document.documentElement.dataset.density = "compact";
    render(<AppearanceSettings />);
    expect(screen.getByRole("button", { name: "Compact" })).toHaveAttribute("aria-pressed", "true");
  });

  it("exposes the theme control alongside density", () => {
    render(<AppearanceSettings />);
    expect(screen.getByRole("button", { name: "Switch to dark theme" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Interface density" })).toBeInTheDocument();
  });
});
