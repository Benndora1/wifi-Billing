"use client";

import { X } from "lucide-react";
import { useRef, type ReactNode } from "react";

import { useFocusTrap } from "@/lib/focus-trap";

export interface ModalProps {
  open: boolean;
  title: string;
  description?: string;
  onClose: () => void;
  disabled?: boolean;
  maxWidthClass?: string;
  children: ReactNode;
}

export function Modal({
  open,
  title,
  description,
  onClose,
  disabled = false,
  maxWidthClass = "max-w-xl",
  children,
}: ModalProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  useFocusTrap(panelRef, {
    open,
    onClose,
    initialFocusRef: closeBtnRef,
    disabled,
  });

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-navy-950/60 p-4 backdrop-blur-[1px]"
      role="presentation"
      onClick={() => {
        if (!disabled) onClose();
      }}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={`my-8 w-full ${maxWidthClass} rounded-xl border border-border-subtle bg-surface-card p-6 shadow-xl`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-border-subtle pb-4">
          <div>
            <h2 className="text-base font-semibold text-ink-primary">{title}</h2>
            {description && (
              <p className="mt-0.5 text-xs text-ink-muted">{description}</p>
            )}
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            disabled={disabled}
            onClick={onClose}
            aria-label="Close modal"
            className="rounded-lg p-1 text-ink-muted hover:bg-surface-hover hover:text-ink-primary disabled:opacity-50"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="mt-5">{children}</div>
      </div>
    </div>
  );
}
