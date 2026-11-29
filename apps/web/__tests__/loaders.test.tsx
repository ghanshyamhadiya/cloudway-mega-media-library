import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import WorkspaceRouteLoading from "@/app/(app)/loading";

describe("route loading fallback", () => {
  it("announces itself, is marked busy, and draws frame-shaped placeholders", () => {
    const { container } = render(<WorkspaceRouteLoading />);

    expect(screen.getByText("Loading…")).toBeInTheDocument();
    expect(screen.getByRole("main")).toHaveAttribute("aria-busy", "true");
    // Six poster frames, the same 16:9 shape as real tiles, so the page does
    // not jump when content arrives.
    expect(container.querySelectorAll(".skeleton-frame")).toHaveLength(6);
  });

  it("staggers its placeholders so the lamp crosses them in sequence", () => {
    const { container } = render(<WorkspaceRouteLoading />);
    const delays = Array.from(container.querySelectorAll<HTMLElement>(".skeleton-frame")).map((frame) =>
      frame.style.getPropertyValue("--i"),
    );

    expect(new Set(delays).size).toBe(delays.length);
  });
});
