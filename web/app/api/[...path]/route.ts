// Same-origin proxy to the RadAI API, read at request time (API_URL), so one build runs locally and on
// Cloud Run. On Cloud Run the API is private: we attach a Google-signed ID token for the API's URL.
import type { NextRequest } from "next/server";
import { signedInEmail } from "../me/route";

const API_URL = () => (process.env.API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

let cached: { token: string; exp: number } | null = null;

async function idToken(audience: string): Promise<string | null> {
  if (process.env.API_AUTH !== "google") return null;
  if (cached && cached.exp > Date.now() + 60_000) return cached.token;
  const r = await fetch(
    `http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity?audience=${encodeURIComponent(audience)}`,
    { headers: { "Metadata-Flavor": "Google" }, cache: "no-store" },
  );
  if (!r.ok) throw new Error(`metadata server: ${r.status}`);
  const token = await r.text();
  cached = { token, exp: Date.now() + 50 * 60_000 };
  return token;
}

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const base = API_URL();
  const url = `${base}/api/${path.map(encodeURIComponent).join("/")}${req.nextUrl.search}`;
  const headers = new Headers();
  for (const h of ["content-type", "accept"]) {
    const v = req.headers.get(h);
    if (v) headers.set(h, v);
  }
  const token = await idToken(base);
  if (token) headers.set("authorization", `Bearer ${token}`);
  // Who is acting: taken only from IAP's header (clients cannot set it through IAP), never from the browser.
  const user = signedInEmail(req);
  if (user) headers.set("x-careplix-user", user);
  // the reader's "Customer view" choice; the API lets only CarePlix accounts choose the internal view
  const view = req.cookies.get("radai_view")?.value;
  if (view === "customer" || view === "internal") headers.set("x-radai-audience", view);
  const init: RequestInit & { duplex?: string } = { method: req.method, headers, cache: "no-store" };
  if (req.method !== "GET" && req.method !== "HEAD") {
    init.body = req.body;
    init.duplex = "half";
  }
  try {
    const r = await fetch(url, init);
    const out = new Headers();
    for (const h of ["content-type", "cache-control"]) {
      const v = r.headers.get(h);
      if (v) out.set(h, v);
    }
    return new Response(r.body, { status: r.status, headers: out });
  } catch {
    return Response.json({ detail: "RadAI API is not reachable" }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
