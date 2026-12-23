export default function PortalIndexPage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-4 py-12 text-center">
      <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
          WiFlow Hotspot Access
        </p>
        <h1 className="mt-1.5 text-lg font-semibold text-slate-900">WiFlow Captive Portal</h1>
        <p className="mt-2 text-sm text-slate-600">
          Connect to a supported Wi-Fi hotspot to be redirected to your operator&apos;s login page.
        </p>
      </div>
    </main>
  );
}
