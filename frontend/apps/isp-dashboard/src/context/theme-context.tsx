"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useSyncExternalStore,
  type ReactNode,
} from "react";

import { THEME_STORAGE_KEY } from "@/lib/theme-script";

export { THEME_STORAGE_KEY };

export type ThemePreference = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

export function isValidThemePreference(value: unknown): value is ThemePreference {
  return value === "light" || value === "dark" || value === "system";
}

function getSystemThemeSnapshot(): ResolvedTheme {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return "light";
  }
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function getServerSystemThemeSnapshot(): ResolvedTheme {
  return "light";
}

function subscribeSystemTheme(onStoreChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  media.addEventListener("change", onStoreChange);
  return () => media.removeEventListener("change", onStoreChange);
}

const preferenceListeners = new Set<() => void>();
let inMemoryPreference: ThemePreference | null = null;
let storageWriteFailed = false;

function notifyPreferenceChange(): void {
  preferenceListeners.forEach((listener) => listener());
}

function subscribeThemePreference(onStoreChange: () => void): () => void {
  preferenceListeners.add(onStoreChange);
  if (typeof window === "undefined") {
    return () => {
      preferenceListeners.delete(onStoreChange);
    };
  }
  const handleStorage = (event: StorageEvent) => {
    if (event.key === THEME_STORAGE_KEY || event.key === null) {
      inMemoryPreference = null;
      storageWriteFailed = false;
      onStoreChange();
    }
  };
  window.addEventListener("storage", handleStorage);
  return () => {
    preferenceListeners.delete(onStoreChange);
    window.removeEventListener("storage", handleStorage);
  };
}

function readStoredPreference(fallback: ThemePreference): ThemePreference {
  if (typeof window === "undefined") {
    return fallback;
  }
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (isValidThemePreference(raw)) {
      return raw;
    }
    return storageWriteFailed && inMemoryPreference ? inMemoryPreference : fallback;
  } catch {
    return inMemoryPreference ?? fallback;
  }
}

export function resolveTheme(
  preference: ThemePreference,
  systemTheme: ResolvedTheme
): ResolvedTheme {
  return preference === "system" ? systemTheme : preference;
}

export function applyThemeToDocument(resolved: ResolvedTheme): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.classList.toggle("dark", resolved === "dark");
  root.setAttribute("data-theme", resolved);
  root.style.colorScheme = resolved;
}

export interface ThemeContextValue {
  theme: ThemePreference;
  resolvedTheme: ResolvedTheme;
  setTheme: (next: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({
  children,
  defaultTheme = "system",
}: {
  children: ReactNode;
  defaultTheme?: ThemePreference;
}) {
  const getPreferenceSnapshot = useCallback(
    () => readStoredPreference(defaultTheme),
    [defaultTheme]
  );
  const getServerPreferenceSnapshot = useCallback(() => defaultTheme, [defaultTheme]);

  const theme = useSyncExternalStore(
    subscribeThemePreference,
    getPreferenceSnapshot,
    getServerPreferenceSnapshot
  );

  const systemTheme = useSyncExternalStore(
    subscribeSystemTheme,
    getSystemThemeSnapshot,
    getServerSystemThemeSnapshot
  );

  const resolvedTheme = resolveTheme(theme, systemTheme);

  // Synchronize resolved theme to the external DOM element.
  useEffect(() => {
    applyThemeToDocument(resolvedTheme);
  }, [resolvedTheme]);

  const setTheme = useCallback((next: ThemePreference) => {
    inMemoryPreference = next;
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next);
      storageWriteFailed = false;
    } catch {
      storageWriteFailed = true;
    }
    applyThemeToDocument(resolveTheme(next, getSystemThemeSnapshot()));
    notifyPreferenceChange();
  }, []);

  const value = useMemo<ThemeContextValue>(
    () => ({
      theme,
      resolvedTheme,
      setTheme,
    }),
    [theme, resolvedTheme, setTheme]
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) {
    return {
      theme: "system",
      resolvedTheme: "light",
      setTheme: () => {},
    };
  }
  return ctx;
}
