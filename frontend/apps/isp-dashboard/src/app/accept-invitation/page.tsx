"use client";

import Link from "next/link";
import { useState } from "react";

import { apiRequest } from "@/lib/auth-api";

export default function AcceptInvitationPage() {
  const [token, setToken] = useState("");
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

    const payload: Record<string, string> = { token };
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
    setMessage(res.data?.message || "Invitation accepted.");
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-6 py-12">
      <div className="rounded-xl border border-slate-200 bg-white p-8 shadow-sm">
        <h1 className="text-xl font-semibold text-slate-900">Accept staff invitation</h1>
        <p className="mt-1 text-sm text-slate-600">
          Leave full name and password blank if you already have a WiFiFlow account.
        </p>
        {error && (
          <div className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">
            {error}
          </div>
        )}
        {message && (
          <div className="mt-4 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
            {message}
          </div>
        )}
        <form onSubmit={handleSubmit} className="mt-6 space-y-4">
          <div>
            <label htmlFor="token" className="block text-sm font-medium text-slate-700">
              Invitation token
            </label>
            <input
              id="token"
              type="text"
              required
              value={token}
              onChange={(e) => setToken(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label htmlFor="fullName" className="block text-sm font-medium text-slate-700">
              Full name (new accounts)
            </label>
            <input
              id="fullName"
              type="text"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label htmlFor="password" className="block text-sm font-medium text-slate-700">
              Password (new accounts)
            </label>
            <input
              id="password"
              type="password"
              minLength={10}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
          >
            {loading ? "Accepting..." : "Accept invitation"}
          </button>
        </form>
        <div className="mt-6 border-t border-slate-100 pt-4 text-center text-xs">
          <Link href="/login" className="font-medium text-sky-600 hover:underline">
            Return to sign in
          </Link>
        </div>
      </div>
    </main>
  );
}
