import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  AlertBannerStrip,
  AreaTrendChart,
  DonutChart,
  MetricProgressBar,
  ViewModeToggle,
} from "./index";

describe("M14.2 shared UI primitives", () => {
  describe("AreaTrendChart", () => {
    it("renders loading, empty, and accessible interactive data states", async () => {
      const user = userEvent.setup();
      const { rerender } = render(
        <AreaTrendChart title="Revenue Trend" points={[]} loading />
      );
      expect(screen.getByLabelText("Loading Revenue Trend")).toHaveAttribute(
        "aria-busy",
        "true"
      );

      rerender(
        <AreaTrendChart
          title="Revenue Trend"
          points={[]}
          emptyMessage="No revenue recorded"
        />
      );
      expect(screen.getByText("No revenue recorded")).toBeInTheDocument();

      rerender(
        <AreaTrendChart
          title="Revenue Trend"
          subtitle="Last 3 days"
          primaryLabel="Gross"
          secondaryLabel="Net"
          points={[
            { label: "Dec 01", value: 12000, secondaryValue: 11500 },
            { label: "Dec 02", value: 18500, secondaryValue: 18000 },
            { label: "Dec 03", value: 15000, secondaryValue: 14800 },
          ]}
          formatValue={(v) => `KES ${v.toLocaleString()}`}
        />
      );

      expect(screen.getByRole("img", { name: /Revenue Trend/i })).toBeInTheDocument();
      const pointBtn = screen.getByRole("button", {
        name: "Dec 02: Gross KES 18,500, Net KES 18,000",
      });
      await user.hover(pointBtn);
      expect(screen.getByText(/Net KES 18,000/)).toBeInTheDocument();
    });
  });

  describe("DonutChart", () => {
    it("renders loading, empty, and category distribution legend states", () => {
      const { rerender } = render(
        <DonutChart title="Subscriber Status" segments={[]} loading />
      );
      expect(screen.getByLabelText("Loading Subscriber Status")).toHaveAttribute(
        "aria-busy",
        "true"
      );

      rerender(
        <DonutChart
          title="Subscriber Status"
          segments={[]}
          emptyMessage="No subscribers yet"
        />
      );
      expect(screen.getByText("No subscribers yet")).toBeInTheDocument();

      rerender(
        <DonutChart
          title="Subscriber Status"
          centerLabel="Subscribers"
          segments={[
            { key: "active", label: "Active", value: 80, color: "#10b981" },
            { key: "suspended", label: "Suspended", value: 15, color: "#f59e0b" },
            { key: "expired", label: "Expired", value: 5, color: "#f43f5e" },
          ]}
        />
      );

      expect(
        screen.getByRole("img", { name: /Subscriber Status/i })
      ).toBeInTheDocument();
      expect(screen.getByText("100")).toBeInTheDocument();
      expect(screen.getByText("Active")).toBeInTheDocument();
      expect(screen.getByText("(80%)")).toBeInTheDocument();
    });
  });

  describe("MetricProgressBar", () => {
    it("handles zero, missing, normal, and clamped values with accessible semantics", () => {
      render(
        <div>
          <MetricProgressBar label="CPU Load" value={0} />
          <MetricProgressBar label="Memory" value={null} />
          <MetricProgressBar label="Quota" value={140} max={100} />
        </div>
      );

      const cpu = screen.getByRole("progressbar", { name: "CPU Load" });
      expect(cpu).toHaveAttribute("aria-valuenow", "0");
      expect(cpu).toHaveAttribute("aria-valuetext", "0%");

      const memory = screen.getByRole("progressbar", { name: "Memory" });
      expect(memory).not.toHaveAttribute("aria-valuenow");
      expect(memory).toHaveAttribute("aria-valuetext", "No data available");
      expect(screen.getByText("N/A")).toBeInTheDocument();

      const quota = screen.getByRole("progressbar", { name: "Quota" });
      expect(quota).toHaveAttribute("aria-valuenow", "100");
      expect(quota).toHaveAttribute("aria-valuetext", "100%");
    });
  });

  describe("ViewModeToggle", () => {
    it("switches between Cards and Table via click and keyboard", async () => {
      const user = userEvent.setup();
      const onChange = vi.fn();

      render(<ViewModeToggle value="cards" onChange={onChange} />);

      const cardsRadio = screen.getByRole("radio", { name: "Cards" });
      const tableRadio = screen.getByRole("radio", { name: "Table" });

      expect(cardsRadio).toHaveAttribute("aria-checked", "true");
      expect(tableRadio).toHaveAttribute("aria-checked", "false");

      await user.click(tableRadio);
      expect(onChange).toHaveBeenCalledWith("table");

      cardsRadio.focus();
      await user.keyboard("{ArrowRight}");
      expect(onChange).toHaveBeenLastCalledWith("table");
    });
  });

  describe("AlertBannerStrip", () => {
    it("uses appropriate ARIA roles and only renders dismiss when onDismiss is provided", async () => {
      const user = userEvent.setup();
      const onDismiss = vi.fn();

      const { rerender } = render(
        <AlertBannerStrip
          variant="critical"
          title="Core router unreachable"
          description="mikrotik-core-01 missed 3 health checks."
        />
      );

      expect(screen.getByRole("alert")).toHaveTextContent(
        "Core router unreachable"
      );
      expect(
        screen.queryByRole("button", { name: /dismiss/i })
      ).not.toBeInTheDocument();

      rerender(
        <AlertBannerStrip
          variant="info"
          title="Maintenance window scheduled"
          onDismiss={onDismiss}
          action={<button type="button">Details</button>}
        />
      );

      expect(screen.getByRole("status")).toHaveTextContent(
        "Maintenance window scheduled"
      );
      expect(screen.getByRole("button", { name: "Details" })).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Dismiss alert" }));
      expect(onDismiss).toHaveBeenCalledTimes(1);
    });
  });
});
