import { NextResponse } from "next/server";

const API_BASE =
  process.env.INTERNAL_API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  "http://localhost:8000";

export async function GET() {
  try {
    const res = await fetch(`${API_BASE}/api/v1/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(4000),
    });

    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch {
    return NextResponse.json(
      {
        status: "degraded",
        service: "wiflow-api",
        version: "unknown",
        environment: "unknown",
        timestamp: new Date().toISOString(),
        checks: {
          database: "unavailable",
          redis: "unavailable",
        },
      },
      { status: 503 }
    );
  }
}
