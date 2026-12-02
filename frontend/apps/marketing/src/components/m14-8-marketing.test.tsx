import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import PrivacyPage from "@/app/privacy/page";
import SecurityPage from "@/app/security/page";
import TermsPage from "@/app/terms/page";
import { CaptivePortalPreview } from "@/components/CaptivePortalPreview";
import { SiteFooter } from "@/components/SiteFooter";
import { SolutionsTabs } from "@/components/SolutionsTabs";
import { WorkflowShowcase } from "@/components/WorkflowShowcase";

describe("M14.8 Marketing Alignment, Trust Pages & Keyboard Accessibility", () => {
  it("renders Security, Privacy, and Terms pages with accurate tenant-isolation claims and no fake certifications", () => {
    const { unmount: u1 } = render(<SecurityPage />);
    expect(screen.getByRole("heading", { name: /Security & Multi-Tenant Isolation/i })).toBeInTheDocument();
    expect(screen.getByText(/PostgreSQL Row-Level Security/i)).toBeInTheDocument();
    expect(screen.getByText(/AES-256-GCM/i)).toBeInTheDocument();
    expect(screen.queryByText(/SOC 2|ISO 27001|PCI DSS/i)).not.toBeInTheDocument();
    u1();

    const { unmount: u2 } = render(<PrivacyPage />);
    expect(screen.getByRole("heading", { name: /Privacy Policy/i })).toBeInTheDocument();
    expect(screen.getByText(/synthetic sample data/i)).toBeInTheDocument();
    u2();

    render(<TermsPage />);
    expect(screen.getByRole("heading", { name: /Terms of Service/i })).toBeInTheDocument();
    expect(screen.getByText(/Direct-Merchant Responsibility/i)).toBeInTheDocument();
  });

  it("supports interactive Pesapal/M-Pesa/Voucher tabs and selectable packages in CaptivePortalPreview", async () => {
    const user = userEvent.setup();
    render(<CaptivePortalPreview />);

    await user.click(screen.getByRole("button", { name: /Pesapal/i }));
    expect(screen.getByText(/Continue to Pesapal Hosted Checkout/i)).toBeInTheDocument();

    const dailyPkg = screen.getByRole("radio", { name: /Daily Unlimited/i });
    await user.click(dailyPkg);
    expect(dailyPkg).toHaveAttribute("aria-checked", "true");
  });

  it("supports Arrow-key keyboard navigation and aria-controls on WorkflowShowcase and SolutionsTabs", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<WorkflowShowcase />);

    const firstTab = screen.getByRole("tab", { name: /1\. Select Plan/i });
    expect(firstTab).toHaveAttribute("aria-controls", "workflow-tabpanel");
    firstTab.focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: /2\. M-Pesa Pay/i })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText(/Pesapal API 3\.0 hosted checkout/i)).toBeInTheDocument();
    unmount();

    render(<SolutionsTabs />);
    const hotspotTab = screen.getByRole("tab", { name: /Hotspot Operators/i });
    expect(hotspotTab).toHaveAttribute("aria-controls", "solutions-tabpanel");
    hotspotTab.focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: /Estates & Apartments/i })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("links Security, Privacy, and Terms pages in SiteFooter", () => {
    render(<SiteFooter />);
    expect(screen.getByRole("link", { name: /Security & Isolation/i })).toHaveAttribute("href", "/security");
    expect(screen.getByRole("link", { name: /Privacy Policy/i })).toHaveAttribute("href", "/privacy");
    expect(screen.getByRole("link", { name: /Terms of Service/i })).toHaveAttribute("href", "/terms");
  });
});
