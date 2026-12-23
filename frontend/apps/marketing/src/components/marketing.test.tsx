import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import DemoPage from "@/app/demo/page";
import HomePage from "@/app/page";
import PricingPage from "@/app/pricing/page";
import { CaptivePortalPreview } from "@/components/CaptivePortalPreview";
import { ContactForm } from "@/components/ContactForm";
import { SiteHeader } from "@/components/SiteHeader";
import { SolutionsTabs } from "@/components/SolutionsTabs";
import { WorkflowShowcase } from "@/components/WorkflowShowcase";

vi.mock("next/navigation", () => ({
  usePathname: () => "/features",
}));

describe("@wiflow/marketing UI & interactions (M12.11.2)", () => {
  it("renders accessible desktop navigation, active state, and Escape-closable mobile menu", async () => {
    const user = userEvent.setup();
    render(<SiteHeader />);

    const featuresLink = screen.getByRole("link", { name: "Features" });
    expect(featuresLink).toHaveAttribute("aria-current", "page");
    expect(screen.queryByRole("link", { name: /Explore Demo/i })).not.toBeInTheDocument();

    const toggleBtn = screen.getByRole("button", { name: /Open navigation menu/i });
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");

    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("navigation", { name: /Mobile navigation/i })).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("navigation", { name: /Mobile navigation/i })).not.toBeInTheDocument();
  });

  it("switches through the 4-step subscriber-to-connect workflow showcase", async () => {
    const user = userEvent.setup();
    render(<WorkflowShowcase />);

    expect(screen.getByText(/Subscriber Selects a Package/i)).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /2\. M-Pesa Pay/i }));
    expect(screen.getByText(/Idempotent M-Pesa STK Push/i)).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /4\. Connect/i }));
    expect(screen.getByText(/Instant MikroTik Hotspot Login/i)).toBeInTheDocument();
  });

  it("toggles captive portal preview between M-Pesa and Voucher modes with illustrative badge", async () => {
    const user = userEvent.setup();
    render(<CaptivePortalPreview />);

    expect(screen.getByText(/Illustrative Preview/i)).toBeInTheDocument();
    expect(screen.getByText(/Pay with M-Pesa STK Push/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Voucher/i }));
    expect(screen.getByText(/Redeem & Connect/i)).toBeInTheDocument();
  });

  it("switches across ISP solution segments", async () => {
    const user = userEvent.setup();
    render(<SolutionsTabs />);

    expect(screen.getByText(/Self-Service Wi-Fi Revenue/i)).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /Regional Multi-Site ISPs/i }));
    expect(screen.getByText(/Operate Multiple Sites and Router Fleets/i)).toBeInTheDocument();
    expect(screen.getByText(/regional multi-site ISP deployment/i)).toBeInTheDocument();
  });

  it("validates ContactForm inputs and displays confirmation summary on valid submission", async () => {
    const user = userEvent.setup();
    render(<ContactForm />);

    // Invalid empty submit
    await user.click(screen.getByRole("button", { name: /Request Demo/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/full name/i);

    await user.type(screen.getByLabelText(/Full name/i), "Amina Ochieng");
    await user.type(screen.getByLabelText(/ISP \/ Company name/i), "Coastline Fiber Ltd");
    await user.type(screen.getByLabelText(/Work email/i), "not-an-email");
    await user.click(screen.getByRole("button", { name: /Request Demo/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/valid work email/i);

    await user.clear(screen.getByLabelText(/Work email/i));
    await user.type(screen.getByLabelText(/Work email/i), "amina@coastline.example");
    await user.click(screen.getByRole("button", { name: /Request Demo/i }));

    expect(screen.getByRole("status")).toHaveTextContent(/Demo Request Prepared/i);
    expect(screen.getByText("Coastline Fiber Ltd")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Submit Another Enquiry/i }));
    expect(screen.getByLabelText(/Full name/i)).toHaveValue("");
  });

  it("renders HomePage and PricingPage with request-a-quote messaging and no fabricated pricing", () => {
    const { unmount } = render(<HomePage />);
    expect(
      screen.getByRole("heading", { name: /Run Your Entire Wi-Fi ISP Business/i }),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/Illustrative Preview/i).length).toBeGreaterThanOrEqual(2);
    unmount();

    render(<PricingPage />);
    expect(screen.getAllByText(/Request a Quote/i).length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText(/\$\d+/)).not.toBeInTheDocument();
  });

  it("links DemoPage Console and Captive Portal cards directly to /demo/workspace in public preview", () => {
    render(<DemoPage />);
    expect(screen.getByRole("link", { name: /Launch Interactive Console Demo/i })).toHaveAttribute(
      "href",
      "/demo/workspace",
    );
    expect(screen.getByRole("link", { name: /Try Captive Portal in Live Demo/i })).toHaveAttribute(
      "href",
      "/demo/workspace",
    );
  });
});
