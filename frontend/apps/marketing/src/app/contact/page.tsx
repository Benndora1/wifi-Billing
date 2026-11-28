import { Building2, Clock, ShieldCheck } from "lucide-react";
import type { Metadata } from "next";

import { ContactForm } from "@/components/ContactForm";

export const metadata: Metadata = {
  title: "Contact & Request Demo",
  description:
    "Schedule a tailored WiFlow demonstration or request a commercial quote for your Wi-Fi hotspot or ISP network.",
};

export default function ContactPage() {
  return (
    <>
      <section className="border-b border-slate-200 bg-slate-50 py-16 sm:py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
          <div className="max-w-3xl">
            <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
              Contact &amp; Sales
            </p>
            <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-900 sm:text-5xl">
              Schedule a WiFlow Walkthrough
            </h1>
            <p className="mt-4 text-base leading-relaxed text-slate-600">
              Share your network size and goals to arrange a live demonstration of the ISP
              Operations Console and Branded Captive Portal.
            </p>
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <div className="grid grid-cols-1 gap-10 lg:grid-cols-12">
          <div className="lg:col-span-7">
            <ContactForm />
          </div>

          <aside className="space-y-4 lg:col-span-5">
            <div className="rounded-2xl border border-slate-200 bg-slate-50 p-6">
              <h2 className="text-base font-bold text-slate-900">What Happens Next</h2>
              <ul className="mt-4 space-y-4 text-sm text-slate-700">
                <li className="flex items-start gap-3">
                  <Clock className="mt-0.5 h-5 w-5 shrink-0 text-sky-600" aria-hidden="true" />
                  <div>
                    <p className="font-semibold text-slate-900">1. Discovery Call</p>
                    <p className="mt-0.5 text-xs text-slate-600">
                      We review your MikroTik router topology, site count, and M-Pesa billing flow.
                    </p>
                  </div>
                </li>
                <li className="flex items-start gap-3">
                  <Building2 className="mt-0.5 h-5 w-5 shrink-0 text-sky-600" aria-hidden="true" />
                  <div>
                    <p className="font-semibold text-slate-900">2. Tailored Live Walkthrough</p>
                    <p className="mt-0.5 text-xs text-slate-600">
                      See subscriber checkout, FreeRADIUS provisioning, reconciliation, and NOC
                      alerting in action.
                    </p>
                  </div>
                </li>
                <li className="flex items-start gap-3">
                  <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-sky-600" aria-hidden="true" />
                  <div>
                    <p className="font-semibold text-slate-900">3. Commercial Proposal</p>
                    <p className="mt-0.5 text-xs text-slate-600">
                      Receive a clear SaaS plan quote and onboarding roadmap tailored to your ISP.
                    </p>
                  </div>
                </li>
              </ul>
            </div>
          </aside>
        </div>
      </section>
    </>
  );
}
