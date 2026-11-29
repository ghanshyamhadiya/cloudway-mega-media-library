import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { ThemeToggle } from "@/components/theme-toggle";

describe("ThemeToggle", () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.dataset.theme = "light";
  });

  it("starts from the light default and switches the document theme", () => {
    render(<ThemeToggle />);
    const button = screen.getByRole("button", { name: "Switch to dark theme" });

    fireEvent.click(button);
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("cloudway-theme")).toBe("dark");
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Switch to light theme" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(localStorage.getItem("cloudway-theme")).toBe("light");
  });

  it("adds a transition class so only colors animate during the swap", () => {
    render(<ThemeToggle />);
    fireEvent.click(screen.getByRole("button", { name: "Switch to dark theme" }));
    expect(document.documentElement.classList.contains("theme-transition")).toBe(true);
  });

  it("reflects the theme already applied before hydration", () => {
    document.documentElement.dataset.theme = "dark";
    render(<ThemeToggle />);
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeInTheDocument();
  });

  it("keeps multiple toggles in sync", () => {
    render(
      <>
        <ThemeToggle className="one" />
        <ThemeToggle className="two" />
      </>,
    );
    expect(screen.getAllByRole("button", { name: "Switch to dark theme" })).toHaveLength(2);
    fireEvent.click(screen.getAllByRole("button", { name: "Switch to dark theme" })[0]!);
    expect(screen.getAllByRole("button", { name: "Switch to light theme" })).toHaveLength(2);
  });
});
