import type { Metadata } from "next";

import { CtaBanner } from "@/components/CtaBanner";
import { SolutionsTabs } from "@/components/SolutionsTabs";

export const metadata: Metadata = {
  title: "ISP Solutions",
  description:
    "See how WiFlow supports hotspot operators, residential estates, campuses, and regional multi-site ISPs with automated billing and MikroTik provisioning.",
};

export default function SolutionsPage() {
  return (
    <>
      <section className="border-b border-slate-200 bg-slate-50 py-16 sm:py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
          <div className="max-w-3xl">
            <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
              Solutions by Segment
            </p>
            <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-900 sm:text-5xl">
              Tailored for Every Wi-Fi Business Model
            </h1>
            <p className="mt-4 text-base leading-relaxed text-slate-600">
              Whether you operate a single commercial hotspot or a distributed multi-site ISP
              network, WiFlow adapts to your packages, routers, and team structure.
            </p>
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <SolutionsTabs />
      </section>

      <CtaBanner />
    </>
  );
}
