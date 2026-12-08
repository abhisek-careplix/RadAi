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
