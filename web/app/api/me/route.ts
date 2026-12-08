// The signed-in CarePlix account. On Cloud Run the web app sits behind Google Identity-Aware Proxy (careplix.com
// accounts only); IAP sets X-Goog-Authenticated-User-Email ("accounts.google.com:name@careplix.com") on every request.
// Locally there is no sign-in and this returns null.
import type { NextRequest } from "next/server";

export function signedInEmail(req: NextRequest): string | null {
  const v = req.headers.get("x-goog-authenticated-user-email");
  return v ? v.replace(/^accounts\.google\.com:/, "").slice(0, 120) : null;
}

export function GET(req: NextRequest) {
  return Response.json({ email: signedInEmail(req) }, { headers: { "cache-control": "no-store" } });
}
