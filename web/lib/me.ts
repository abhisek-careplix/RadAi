"use client";

import { useEffect, useState } from "react";

let cached: Promise<string | null> | null = null;

/** The signed-in CarePlix account (Google sign-in on the hosted platform), or null when running locally. */
export function useMe(): { email: string | null; loaded: boolean } {
  const [state, setState] = useState<{ email: string | null; loaded: boolean }>({ email: null, loaded: false });
  useEffect(() => {
    cached ??= fetch("/api/me", { cache: "no-store" }).then((r) => r.json()).then((j) => j.email ?? null).catch(() => null);
    cached.then((email) => setState({ email, loaded: true }));
  }, []);
  return state;
}

export type Audience = "internal" | "customer";
export type ReaderView = { audience: Audience; canSwitch: boolean };
let viewCached: Promise<ReaderView> | null = null;

/** Who is reading (from the API): "internal" shows model information (the AI details tab, the AI models pages);
 * "customer" shows clinical wording only. null until known, so nothing model-specific flashes on screen. */
export function useAudience(): ReaderView | null {
  const [view, setView] = useState<ReaderView | null>(null);
  useEffect(() => {
    viewCached ??= fetch("/api/audience", { cache: "no-store" }).then((r) => r.json())
      .then((j) => ({ audience: j.audience === "internal" ? "internal" : "customer", canSwitch: !!j.can_switch } as ReaderView))
      .catch(() => ({ audience: "customer", canSwitch: false } as ReaderView));
    viewCached.then(setView);
  }, []);
  return view;
}

/** A CarePlix account's "Customer view" switch: remembered in a cookie the web proxy forwards to the API. */
export function chooseAudience(audience: Audience) {
  document.cookie = `radai_view=${audience}; path=/; max-age=31536000; samesite=lax`;
  window.location.reload();
}
