"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { apiRequest } from "@/lib/auth-api";

function AcceptInvitationForm() {
  const searchParams = useSearchParams();
  const initialToken = searchParams.get("token") ?? "";

  const [token, setToken] = useState(initialToken);
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setMessage(null);
    setLoading(true);

    const payload: Record<string, string> = { token: token.trim() };
    if (fullName.trim()) payload.full_name = fullName.trim();
    if (password) payload.password = password;

    const res = await apiRequest<{ message: string }>("/api/v1/auth/invitations/accept", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    setLoading(false);
    if (!res.ok) {
      setError(res.error || "Unable to accept invitation.");
      return;
    }
    setPassword("");
    setMessage(res.data?.message || "Invitation accepted.");
  }

  return (
    <div className="rounded-xl border border-border bg-card p-8 shadow-sm">
      <h1 className="text-xl font-semibold text-foreground">Accept staff invitation</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Leave full name and password blank if you already have a WiFlow account.
      </p>

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-700 dark:text-rose-300"
        >
          {error}
        </div>
      )}
      {message && (
        <div
          role="status"
          className="mt-4 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-700 dark:text-emerald-300"
        >
          {message}
        </div>
      )}

      <form onSubmit={handleSubmit} className="mt-6 space-y-4">
        <div>
          <label htmlFor="token" className="block text-sm font-medium text-foreground">
            Invitation token
          </label>
          <input
            id="token"
            type="text"
            required
            value={token}
            onChange={(e) => setToken(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground"
          />
        </div>
        <div>
          <label htmlFor="fullName" className="block text-sm font-medium text-foreground">
            Full name (new accounts)
          </label>
          <input
            id="fullName"
            type="text"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground"
          />
        </div>
        <div>
          <label htmlFor="password" className="block text-sm font-medium text-foreground">
            Password (new accounts)
          </label>
          <input
            id="password"
            type="password"
            minLength={10}
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground"
          />
        </div>
        <button
          type="submit"
          disabled={loading}
          className="w-full rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
        >
          {loading ? "Accepting..." : "Accept invitation"}
        </button>
      </form>

      <div className="mt-6 border-t border-border pt-4 text-center text-xs">
        <Link href="/login" className="font-medium text-primary hover:underline">
          Return to sign in
        </Link>
      </div>
    </div>
  );
}

export default function AcceptInvitationPage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6 py-12">
      <Suspense
        fallback={
          <div className="rounded-xl border border-border bg-card p-8 text-sm text-muted-foreground shadow-sm">
            Loading invitation form...
          </div>
        }
      >
        <AcceptInvitationForm />
      </Suspense>
    </main>
  );
}
