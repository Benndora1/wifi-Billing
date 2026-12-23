"use client";

import { LayoutGrid, Table2 } from "lucide-react";
import { useRef, type KeyboardEvent } from "react";

export type ViewMode = "cards" | "table";

export interface ViewModeToggleProps {
  value: ViewMode;
  onChange: (next: ViewMode) => void;
  label?: string;
  cardsLabel?: string;
  tableLabel?: string;
  className?: string;
}

export function ViewModeToggle({
  value,
  onChange,
  label = "View mode",
  cardsLabel = "Cards",
  tableLabel = "Table",
  className = "",
}: ViewModeToggleProps) {
  const options: { value: ViewMode; label: string; icon: typeof LayoutGrid }[] = [
    { value: "cards", label: cardsLabel, icon: LayoutGrid },
    { value: "table", label: tableLabel, icon: Table2 },
  ];

  const buttonRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const handleKeyDown = (index: number, event: KeyboardEvent<HTMLButtonElement>) => {
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      nextIndex = (index + 1) % options.length;
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      nextIndex = (index - 1 + options.length) % options.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = options.length - 1;
    }
    if (nextIndex !== null) {
      event.preventDefault();
      onChange(options[nextIndex].value);
      buttonRefs.current[nextIndex]?.focus();
    }
  };

  return (
    <div
      role="radiogroup"
      aria-label={label}
      className={`inline-flex items-center rounded-lg border border-border-subtle bg-surface-subtle p-0.5 ${className}`}
    >
      {options.map((opt, idx) => {
        const Icon = opt.icon;
        const selected = value === opt.value;
        return (
          <button
            key={opt.value}
            ref={(el) => {
              buttonRefs.current[idx] = el;
            }}
            type="button"
            role="radio"
            aria-checked={selected}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(opt.value)}
            onKeyDown={(event) => handleKeyDown(idx, event)}
            className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors ${
              selected
                ? "bg-surface-card text-ink-primary shadow-xs ring-1 ring-border-subtle"
                : "text-ink-muted hover:text-ink-primary"
            }`}
          >
            <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
}
