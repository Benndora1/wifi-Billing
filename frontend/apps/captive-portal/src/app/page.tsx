export default function PortalIndexPage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-4 py-12 text-center">
      <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="text-lg font-semibold text-slate-900">WiFiFlow Captive Portal</h1>
        <p className="mt-2 text-sm text-slate-600">
          Connect to a supported Wi-Fi hotspot to be redirected to your operator&apos;s login page.
        </p>
      </div>
    </main>
  );
}
