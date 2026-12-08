"use client";

import { useMe } from "@/lib/me";

/** Signed-in account and sign-out (IAP clears its login cookie on ?gcp-iap-mode=CLEAR_LOGIN_COOKIE). */
export function UserBadge() {
  const { email } = useMe();
  if (!email) return <span className="ml-auto hidden text-ink-3 sm:inline">Research prototype · Not for clinical use</span>;
  return (
    <span className="ml-auto flex shrink-0 items-center gap-3 text-ink-3">
      <span className="hidden lg:inline">Research prototype</span>
      <span className="rounded-full bg-card px-2.5 py-1 text-ink-2 shadow-sm" title="Signed in with your CarePlix Google account">{email}</span>
      {/* a full page load, not client navigation: IAP must see the request to clear its cookie */}
      {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
      <a href="/?gcp-iap-mode=CLEAR_LOGIN_COOKIE" className="text-accent">Sign out</a>
    </span>
  );
}
