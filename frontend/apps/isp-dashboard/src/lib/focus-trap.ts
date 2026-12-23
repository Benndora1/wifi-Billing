import { useEffect, useRef, type RefObject } from "react";

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "[tabindex]:not([tabindex='-1'])",
].join(", ");

/**
 * Accessible focus management hook for modals and drawers:
 * - Captures previously focused element on open and restores focus on close.
 * - Moves initial focus into the container (or preferred ref) ONCE when opened.
 * - Traps Tab / Shift+Tab cycling within the container.
 * - Handles Escape key dismissal when `onClose` is enabled.
 */
export function useFocusTrap(
  containerRef: RefObject<HTMLElement | null>,
  {
    open,
    onClose,
    initialFocusRef,
    disabled = false,
  }: {
    open: boolean;
    onClose?: () => void;
    initialFocusRef?: RefObject<HTMLElement | null>;
    disabled?: boolean;
  }
): void {
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  const disabledRef = useRef(disabled);

  useEffect(() => {
    onCloseRef.current = onClose;
    disabledRef.current = disabled;
  });

  useEffect(() => {
    if (!open) return;

    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    const container = containerRef.current;
    if (initialFocusRef?.current) {
      initialFocusRef.current.focus();
    } else if (container) {
      const first = container.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
      (first || container).focus();
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !disabledRef.current && onCloseRef.current) {
        event.preventDefault();
        onCloseRef.current();
        return;
      }

      if (event.key !== "Tab" || !containerRef.current) return;
      const focusables = Array.from(
        containerRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      ).filter((el) => el.offsetParent !== null || el === document.activeElement);

      if (focusables.length === 0) {
        event.preventDefault();
        return;
      }

      const firstEl = focusables[0];
      const lastEl = focusables[focusables.length - 1];
      const active = document.activeElement;

      if (event.shiftKey) {
        if (active === firstEl || !containerRef.current.contains(active)) {
          event.preventDefault();
          lastEl.focus();
        }
      } else if (active === lastEl || !containerRef.current.contains(active)) {
        event.preventDefault();
        firstEl.focus();
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      previousFocusRef.current?.focus();
    };
  }, [open, containerRef, initialFocusRef]);
}
