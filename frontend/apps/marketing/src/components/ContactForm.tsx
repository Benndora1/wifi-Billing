"use client";

import { CheckCircle2, Send } from "lucide-react";
import { useState } from "react";

interface EnquiryFormState {
  fullName: string;
  companyName: string;
  email: string;
  phone: string;
  routerScale: string;
  focusArea: string;
  message: string;
}

const INITIAL_STATE: EnquiryFormState = {
  fullName: "",
  companyName: "",
  email: "",
  phone: "",
  routerScale: "1-5 routers",
  focusArea: "Live Product Demo",
  message: "",
};

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function ContactForm() {
  const [form, setForm] = useState<EnquiryFormState>(INITIAL_STATE);
  const [error, setError] = useState<string | null>(null);
  const [submitted, setSubmitted] = useState<EnquiryFormState | null>(null);
  const [copiedSummary, setCopiedSummary] = useState(false);

  async function handleCopySummary(summary: EnquiryFormState) {
    if (typeof navigator === "undefined" || !navigator.clipboard) return;
    const text = [
      `WiFlow Demo / Quote Enquiry`,
      `Name: ${summary.fullName}`,
      `Organization: ${summary.companyName}`,
      `Email: ${summary.email}`,
      summary.phone ? `Phone: ${summary.phone}` : null,
      `Network Size: ${summary.routerScale}`,
      `Primary Interest: ${summary.focusArea}`,
      summary.message ? `Notes: ${summary.message}` : null,
    ]
      .filter(Boolean)
      .join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopiedSummary(true);
      window.setTimeout(() => setCopiedSummary(false), 2500);
    } catch {
      // Clipboard unavailable in restricted browser context; ignore gracefully.
    }
  }

  function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);

    if (form.fullName.trim().length < 2) {
      setError("Please enter your full name.");
      return;
    }
    if (form.companyName.trim().length < 2) {
      setError("Please enter your ISP or organization name.");
      return;
    }
    if (!EMAIL_RE.test(form.email.trim())) {
      setError("Please enter a valid work email address.");
      return;
    }

    setSubmitted({
      ...form,
      fullName: form.fullName.trim(),
      companyName: form.companyName.trim(),
      email: form.email.trim(),
      phone: form.phone.trim(),
      message: form.message.trim(),
    });
  }

  if (submitted) {
    return (
      <div
        role="status"
        aria-live="polite"
        className="rounded-2xl border border-emerald-200 bg-white p-6 shadow-sm sm:p-8"
      >
        <div className="flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-100 text-emerald-700">
            <CheckCircle2 className="h-5 w-5" aria-hidden="true" />
          </span>
          <div>
            <h2 className="text-lg font-bold text-slate-900">Demo Request Prepared</h2>
            <p className="text-xs text-slate-600">
              Thank you, {submitted.fullName}. Your enquiry summary is ready below.
            </p>
          </div>
        </div>

        <dl className="mt-6 space-y-2 rounded-xl bg-slate-50 p-4 text-xs text-slate-700">
          <div className="flex justify-between gap-4">
            <dt className="font-medium text-slate-500">Organization</dt>
            <dd className="font-semibold text-slate-900">{submitted.companyName}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt className="font-medium text-slate-500">Email</dt>
            <dd className="text-slate-900">{submitted.email}</dd>
          </div>
          {submitted.phone && (
            <div className="flex justify-between gap-4">
              <dt className="font-medium text-slate-500">Phone</dt>
              <dd className="text-slate-900">{submitted.phone}</dd>
            </div>
          )}
          <div className="flex justify-between gap-4">
            <dt className="font-medium text-slate-500">Network Size</dt>
            <dd className="text-slate-900">{submitted.routerScale}</dd>
          </div>
          <div className="flex justify-between gap-4">
            <dt className="font-medium text-slate-500">Primary Interest</dt>
            <dd className="text-slate-900">{submitted.focusArea}</dd>
          </div>
        </dl>

        <p className="mt-4 text-xs leading-relaxed text-slate-500">
          Preview mode notice: This static marketing preview validates your enquiry locally without
          transmitting data to a remote CRM endpoint. Connect your deployment enquiry webhook or
          sales inbox in production.
        </p>

        <div className="mt-5 flex flex-wrap gap-2.5">
          <button
            type="button"
            onClick={() => void handleCopySummary(submitted)}
            className="min-h-[44px] rounded-xl bg-sky-700 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2"
          >
            {copiedSummary ? "Enquiry Summary Copied" : "Copy Enquiry Summary"}
          </button>
          <button
            type="button"
            onClick={() => {
              setSubmitted(null);
              setCopiedSummary(false);
              setForm(INITIAL_STATE);
            }}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2"
          >
            Submit Another Enquiry
          </button>
        </div>
      </div>
    );
  }

  return (
    <form
      onSubmit={handleSubmit}
      noValidate
      className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8"
    >
      <h2 className="text-lg font-bold text-slate-900">Request a Demo or Commercial Quote</h2>
      <p className="mt-1 text-sm text-slate-600">
        Tell us about your hotspot or ISP operation so we can tailor your walkthrough.
      </p>

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700"
        >
          {error}
        </div>
      )}

      <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="fullName" className="block text-xs font-semibold text-slate-700">
            Full name *
          </label>
          <input
            id="fullName"
            name="fullName"
            type="text"
            required
            value={form.fullName}
            onChange={(e) => setForm((p) => ({ ...p, fullName: e.target.value }))}
            placeholder="Jane Doe"
            className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/30"
          />
        </div>

        <div>
          <label htmlFor="companyName" className="block text-xs font-semibold text-slate-700">
            ISP / Company name *
          </label>
          <input
            id="companyName"
            name="companyName"
            type="text"
            required
            value={form.companyName}
            onChange={(e) => setForm((p) => ({ ...p, companyName: e.target.value }))}
            placeholder="MetroNet Wi-Fi Ltd"
            className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/30"
          />
        </div>

        <div>
          <label htmlFor="email" className="block text-xs font-semibold text-slate-700">
            Work email *
          </label>
          <input
            id="email"
            name="email"
            type="email"
            required
            value={form.email}
            onChange={(e) => setForm((p) => ({ ...p, email: e.target.value }))}
            placeholder="ops@metronet.example"
            className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/30"
          />
        </div>

        <div>
          <label htmlFor="phone" className="block text-xs font-semibold text-slate-700">
            Phone number (optional)
          </label>
          <input
            id="phone"
            name="phone"
            type="tel"
            value={form.phone}
            onChange={(e) => setForm((p) => ({ ...p, phone: e.target.value }))}
            placeholder="+254712345678"
            className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/30"
          />
        </div>

        <div>
          <label htmlFor="routerScale" className="block text-xs font-semibold text-slate-700">
            Estimated MikroTik routers
          </label>
          <select
            id="routerScale"
            name="routerScale"
            value={form.routerScale}
            onChange={(e) => setForm((p) => ({ ...p, routerScale: e.target.value }))}
            className="mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 focus:border-sky-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/30"
          >
            <option value="1-5 routers">1–5 routers</option>
            <option value="6-25 routers">6–25 routers</option>
            <option value="26-100 routers">26–100 routers</option>
            <option value="100+ routers">100+ routers</option>
          </select>
        </div>

        <div>
          <label htmlFor="focusArea" className="block text-xs font-semibold text-slate-700">
            Primary interest
          </label>
          <select
            id="focusArea"
            name="focusArea"
            value={form.focusArea}
            onChange={(e) => setForm((p) => ({ ...p, focusArea: e.target.value }))}
            className="mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 focus:border-sky-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/30"
          >
            <option value="Live Product Demo">Live Product Demo</option>
            <option value="Commercial Pricing Quote">Commercial Pricing Quote</option>
            <option value="MikroTik & FreeRADIUS Migration">MikroTik &amp; FreeRADIUS Migration</option>
            <option value="Enterprise Partnership">Enterprise Partnership</option>
          </select>
        </div>
      </div>

      <div className="mt-4">
        <label htmlFor="message" className="block text-xs font-semibold text-slate-700">
          Deployment notes (optional)
        </label>
        <textarea
          id="message"
          name="message"
          rows={4}
          value={form.message}
          onChange={(e) => setForm((p) => ({ ...p, message: e.target.value }))}
          placeholder="Tell us about your hotspot sites, M-Pesa Paybill/Till setup, or rollout timeline..."
          className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none"
        />
      </div>

      <button
        type="submit"
        className="mt-6 inline-flex w-full items-center justify-center gap-2 rounded-xl bg-sky-700 px-5 py-3 text-sm font-semibold text-white shadow-xs transition hover:bg-sky-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2 sm:w-auto"
      >
        <Send className="h-4 w-4" aria-hidden="true" />
        Request Demo
      </button>
    </form>
  );
}
