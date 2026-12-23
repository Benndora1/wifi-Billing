import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  ConfirmDialog,
  DataTable,
  KpiCard,
  SearchFilterBar,
  StatusBadge,
  toneForStatus,
} from "./index";

describe("Reusable UI components", () => {
  it("renders DataTable loading, empty, error+retry, and row states", async () => {
    const user = userEvent.setup();
    const columns = [
      { key: "name", header: "Name", render: (r: { id: string; name: string }) => r.name },
    ];

    const { rerender } = render(
      <DataTable columns={columns} rows={[]} rowKey={(r) => r.id} loading />
    );
    expect(screen.getByLabelText("Loading table")).toBeInTheDocument();

    rerender(
      <DataTable
        columns={columns}
        rows={[]}
        rowKey={(r) => r.id}
        emptyTitle="No routers"
        emptyDescription="Register a router to get started."
      />
    );
    expect(screen.getByText("No routers")).toBeInTheDocument();

    const retry = vi.fn();
    rerender(
      <DataTable
        columns={columns}
        rows={[]}
        rowKey={(r) => r.id}
        error="API unreachable"
        onRetry={retry}
      />
    );
    await user.click(screen.getByRole("button", { name: /retry/i }));
    expect(retry).toHaveBeenCalledTimes(1);

    const onPageChange = vi.fn();
    rerender(
      <DataTable
        columns={columns}
        rows={[{ id: "1", name: "Core-MikroTik-01" }]}
        rowKey={(r) => r.id}
        pagination={{ page: 1, pageSize: 1, totalItems: 2, onPageChange }}
      />
    );
    expect(screen.getByText("Core-MikroTik-01")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(onPageChange).toHaveBeenCalledWith(2);
  });

  it("handles ConfirmDialog confirm and cancel interactions", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onCancel = vi.fn();

    render(
      <ConfirmDialog
        open
        title="Revoke session?"
        description="This immediately ends the session."
        confirmLabel="Revoke"
        variant="danger"
        onConfirm={onConfirm}
        onCancel={onCancel}
      />
    );

    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Revoke" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("renders KpiCard, StatusBadge tone mapping, and SearchFilterBar reset", async () => {
    const user = userEvent.setup();
    const onReset = vi.fn();
    const onSearch = vi.fn();

    render(
      <div>
        <KpiCard title="Active Plan" value="Enterprise" subtitle="KES · EAT" />
        <StatusBadge label="ONLINE" tone={toneForStatus("ONLINE")} dot />
        <SearchFilterBar
          searchValue="mikrotik"
          onSearchChange={onSearch}
          hasActiveFilters
          onReset={onReset}
        />
      </div>
    );

    expect(screen.getByText("Enterprise")).toBeInTheDocument();
    expect(screen.getByText("ONLINE")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /reset/i }));
    expect(onReset).toHaveBeenCalledTimes(1);
  });
});
