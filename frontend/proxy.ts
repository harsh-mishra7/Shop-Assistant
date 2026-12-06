import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

const BACKEND_URL = (process.env.BACKEND_URL ?? "http://localhost:8000").replace(/\/+$/, "");

// The chat page may be framed only by the website of the store it belongs to.
// Unknown or inactive stores, and any failure to find out, mean nobody may frame it.
async function frameAncestorsFor(publicId: string | null): Promise<string> {
  if (!publicId) return "'none'";
  try {
    const res = await fetch(`${BACKEND_URL}/api/chat/stores/${encodeURIComponent(publicId)}`, {
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    if (!res.ok) return "'none'";
    const body: unknown = await res.json();
    const allowed = (body as { allowedOrigin?: unknown } | null)?.allowedOrigin;
    if (typeof allowed !== "string") return "'none'";
    const url = new URL(allowed);
    if (url.protocol !== "http:" && url.protocol !== "https:") return "'none'";
    // url.origin is rebuilt by the parser, so it cannot carry spaces, semicolons or line breaks.
    return url.origin;
  } catch {
    return "'none'";
  }
}

export async function proxy(request: NextRequest) {
  const ancestors = await frameAncestorsFor(request.nextUrl.searchParams.get("store"));
  const response = NextResponse.next();
  response.headers.set("Content-Security-Policy", `frame-ancestors ${ancestors}`);
  response.headers.set("Cache-Control", "no-store");
  return response;
}

export const config = {
  matcher: ["/widget"],
};
