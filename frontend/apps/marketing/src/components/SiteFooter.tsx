import { Wifi } from "lucide-react";
import Link from "next/link";

export function SiteFooter() {
  return (
    <footer className="border-t border-slate-800 bg-[#0b1222] text-slate-300">
      <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8">
        <div className="grid grid-cols-1 gap-10 md:grid-cols-4">
          <div className="md:col-span-2">
            <Link href="/" className="inline-flex items-center gap-2.5 text-white">
              <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-600 text-white">
                <Wifi className="h-5 w-5" aria-hidden="true" />
              </span>
              <span className="text-lg font-bold tracking-tight">WiFlow</span>
            </Link>
            <p className="mt-3 max-w-md text-sm leading-relaxed text-slate-400">
              Multi-tenant Wi-Fi billing, M-Pesa and Pesapal checkout, MikroTik and FreeRADIUS
              automation, financial reconciliation, and NOC operations in one unified platform for
              modern ISPs.
            </p>
          </div>

          <div>
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
              Platform
            </h2>
            <ul className="mt-3 space-y-2 text-sm">
              <li>
                <Link href="/product" className="text-slate-400 transition hover:text-white">
                  Product Overview
                </Link>
              </li>
              <li>
                <Link href="/features" className="text-slate-400 transition hover:text-white">
                  Features
                </Link>
              </li>
              <li>
                <Link href="/solutions" className="text-slate-400 transition hover:text-white">
                  ISP Solutions
                </Link>
              </li>
              <li>
                <Link href="/demo" className="text-slate-400 transition hover:text-white">
                  Live Demo
                </Link>
              </li>
            </ul>
          </div>

          <div>
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
              Commercial &amp; Trust
            </h2>
            <ul className="mt-3 space-y-2 text-sm">
              <li>
                <Link href="/pricing" className="text-slate-400 transition hover:text-white">
                  Pricing &amp; Plans
                </Link>
              </li>
              <li>
                <Link href="/contact" className="text-slate-400 transition hover:text-white">
                  Request a Demo
                </Link>
              </li>
              <li>
                <Link href="/security" className="text-slate-400 transition hover:text-white">
                  Security &amp; Isolation
                </Link>
              </li>
              <li>
                <Link href="/privacy" className="text-slate-400 transition hover:text-white">
                  Privacy Policy
                </Link>
              </li>
              <li>
                <Link href="/terms" className="text-slate-400 transition hover:text-white">
                  Terms of Service
                </Link>
              </li>
            </ul>
          </div>
        </div>

        <div className="mt-12 flex flex-col items-start justify-between gap-4 border-t border-slate-800 pt-6 text-xs text-slate-400 sm:flex-row sm:items-center">
          <p>&copy; {new Date().getFullYear()} WiFlow. Built for ISP and hotspot operators.</p>
          <p>
            Product previews on this site are illustrative; live metrics are tenant-isolated and
            authoritative from PostgreSQL.
          </p>
        </div>
      </div>
    </footer>
  );
}
