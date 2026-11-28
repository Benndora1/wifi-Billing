import type { Metadata } from "next";

import { GuidedDemoWorkspace } from "@/components/demo/GuidedDemoWorkspace";

export const metadata: Metadata = {
  title: "Interactive ISP Sandbox",
  description:
    "Explore WiFlow's 6-step guided interactive ISP dashboard sandbox with isolated synthetic data and instant reset.",
};

export default function DemoWorkspacePage() {
  return <GuidedDemoWorkspace />;
}
