import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ThemeToggle } from "@/components/ui/theme-toggle";

import { THEME_STORAGE_KEY, ThemeProvider, useTheme } from "./theme-context";

type MediaChangeListener = (event: MediaQueryListEvent) => void;

function installMatchMediaMock(initialDark: boolean) {
  let matches = initialDark;
  const listeners = new Set<MediaChangeListener>();

  const mockMediaQueryList = {
    get matches() {
      return matches;
    },
    media: "(prefers-color-scheme: dark)",
    onchange: null,
    addEventListener: vi.fn((event: string, listener: MediaChangeListener) => {
      if (event === "change") listeners.add(listener);
    }),
    removeEventListener: vi.fn((event: string, listener: MediaChangeListener) => {
      if (event === "change") listeners.delete(listener);
    }),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  };

  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: vi.fn().mockReturnValue(mockMediaQueryList),
  });

  return {
    setSystemDark(nextDark: boolean) {
      matches = nextDark;
      const evt = { matches: nextDark } as MediaQueryListEvent;
      listeners.forEach((fn) => fn(evt));
    },
  };
}

function ThemeStatusProbe() {
  const { theme, resolvedTheme } = useTheme();
  return (
    <div data-testid="theme-probe">
      {theme}:{resolvedTheme}
    </div>
  );
}

describe("ThemeProvider and ThemeToggle", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.classList.remove("dark");
    document.documentElement.removeAttribute("data-theme");
    document.documentElement.style.colorScheme = "";
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("follows system preference by default and updates live on OS change", () => {
    const media = installMatchMediaMock(true);

    render(
      <ThemeProvider>
        <ThemeStatusProbe />
        <ThemeToggle />
      </ThemeProvider>
    );

    expect(screen.getByTestId("theme-probe")).toHaveTextContent("system:dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(screen.getByRole("radio", { name: "System theme" })).toHaveAttribute(
      "aria-checked",
      "true"
    );

    act(() => {
      media.setSystemDark(false);
    });

    expect(screen.getByTestId("theme-probe")).toHaveTextContent("system:light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });

  it("persists explicit light/dark selection and restores it on remount", async () => {
    const user = userEvent.setup();
    installMatchMediaMock(false);

    const { unmount } = render(
      <ThemeProvider>
        <ThemeStatusProbe />
        <ThemeToggle />
      </ThemeProvider>
    );

    await user.click(screen.getByRole("radio", { name: "Dark theme" }));
    expect(screen.getByTestId("theme-probe")).toHaveTextContent("dark:dark");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);

    unmount();
    document.documentElement.classList.remove("dark");

    render(
      <ThemeProvider>
        <ThemeStatusProbe />
        <ThemeToggle />
      </ThemeProvider>
    );

    expect(screen.getByTestId("theme-probe")).toHaveTextContent("dark:dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(screen.getByRole("radio", { name: "Dark theme" })).toHaveAttribute(
      "aria-checked",
      "true"
    );
  });

  it("supports keyboard navigation across Light, System, and Dark options", async () => {
    const user = userEvent.setup();
    installMatchMediaMock(false);

    render(
      <ThemeProvider>
        <ThemeStatusProbe />
        <ThemeToggle />
      </ThemeProvider>
    );

    const systemBtn = screen.getByRole("radio", { name: "System theme" });
    systemBtn.focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByTestId("theme-probe")).toHaveTextContent("dark:dark");
    expect(screen.getByRole("radio", { name: "Dark theme" })).toHaveFocus();

    await user.keyboard("{Home}");
    expect(screen.getByTestId("theme-probe")).toHaveTextContent("light:light");
    expect(screen.getByRole("radio", { name: "Light theme" })).toHaveFocus();
  });
});
