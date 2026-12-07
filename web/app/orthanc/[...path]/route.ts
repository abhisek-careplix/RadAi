// Proxy to the Orthanc PACS so the browser can open OHIF and DICOMweb without its own Orthanc credentials.
// Orthanc's basic-auth credentials stay on the server. On Cloud Run, Orthanc is private: we also send a
// Google ID token in X-Serverless-Authorization (Cloud Run IAM), leaving Authorization for Orthanc.
import type { NextRequest } from "next/server";

const BASE = () => (process.env.ORTHANC_URL || "http://127.0.0.1:8042").replace(/\/$/, "");
let cached: { token: string; exp: number } | null = null;

async function idToken(audience: string): Promise<string | null> {
  if (process.env.ORTHANC_AUTH !== "google") return null;
  if (cached && cached.exp > Date.now() + 60_000) return cached.token;
  const r = await fetch(
    `http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity?audience=${encodeURIComponent(audience)}`,
    { headers: { "Metadata-Flavor": "Google" }, cache: "no-store" },
  );
  if (!r.ok) throw new Error(`metadata server: ${r.status}`);
  cached = { token: await r.text(), exp: Date.now() + 50 * 60_000 };
  return cached.token;
}

async function proxy(req: NextRequest) {
  const base = BASE();
  // Keep the exact path (including a trailing slash): OHIF's relative asset URLs depend on it.
  const rest = req.nextUrl.pathname.replace(/^\/orthanc/, "") || "/";
  const url = `${base}${rest}${req.nextUrl.search}`;
  const headers = new Headers();
  for (const h of ["content-type", "accept", "range"]) {
    const v = req.headers.get(h);
    if (v) headers.set(h, v);
  }
  const user = process.env.ORTHANC_USER || "radai";
  const pass = process.env.ORTHANC_PASSWORD || "radai";
  headers.set("authorization", "Basic " + Buffer.from(`${user}:${pass}`).toString("base64"));
  const token = await idToken(base);
  if (token) headers.set("x-serverless-authorization", `Bearer ${token}`);
  const init: RequestInit & { duplex?: string } = { method: req.method, headers, cache: "no-store", redirect: "manual" };
  if (req.method !== "GET" && req.method !== "HEAD") {
    init.body = req.body;
    init.duplex = "half";
  }
  try {
    const r = await fetch(url, init);
    const out = new Headers();
    for (const h of ["content-type", "cache-control", "content-range", "accept-ranges", "etag"]) {
      const v = r.headers.get(h);
      if (v) out.set(h, v);
    }
    const loc = r.headers.get("location");
    if (loc) out.set("location", loc.startsWith(base) ? `/orthanc${loc.slice(base.length)}` : loc.startsWith("/") ? `/orthanc${loc}` : loc);
    return new Response(r.body, { status: r.status, headers: out });
  } catch {
    return Response.json({ detail: "PACS is not reachable" }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const DELETE = proxy;
