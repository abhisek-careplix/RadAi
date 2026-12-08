import type { Metadata } from "next";
import Link from "next/link";
import { UserBadge } from "@/components/user";
import "./globals.css";

export const metadata: Metadata = {
  title: "CarePlix RadAI",
  description: "TB screening: phone screen, chest X-ray triage and clinician review (research prototype, not for clinical use)",
};

function Nav() {
  return (
    <header className="sticky top-0 z-20 border-b border-line bg-[color-mix(in_srgb,var(--bg)_72%,transparent)] backdrop-blur-xl backdrop-saturate-150">
      <nav className="mx-auto flex h-12 max-w-[1400px] items-center gap-5 overflow-x-auto whitespace-nowrap px-5 text-[13px] sm:gap-7">
        <Link href="/" className="flex shrink-0 items-center gap-2 font-semibold tracking-tight">
          <span className="grid h-6 w-6 place-items-center rounded-[7px] bg-gradient-to-b from-[#2aa7ff] to-[#0062d1] text-white">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
              <path d="M3 12h4l2.5-6 4 12 2.5-6H21" />
            </svg>
          </span>
          CarePlix <span className="font-normal text-ink-2">RadAI</span>
        </Link>
        <Link href="/screen" className="text-ink-2 hover:text-ink">Screen</Link>
        <Link href="/screenings" className="text-ink-2 hover:text-ink">Screenings</Link>
        <Link href="/" className="text-ink-2 hover:text-ink">Worklist</Link>
        <Link href="/track" className="text-ink-2 hover:text-ink">Track</Link>
        <Link href="/engines" className="text-ink-2 hover:text-ink">Model registry</Link>
        <Link href="/accuracy" className="text-ink-2 hover:text-ink">Accuracy</Link>
        <UserBadge />
      </nav>
    </header>
  );
}

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full">
      <body className="flex min-h-full flex-col">
        <Nav />
        <main className="mx-auto w-full max-w-[1400px] flex-1 px-5 pb-16 pt-8">{children}</main>
        <footer className="border-t border-line py-6 text-center text-xs text-ink-3">
          CarePlix RadAI is a research prototype. AI outputs support, and never replace, review by a qualified clinician.
          Not a medical device. Use de-identified data only.
        </footer>
      </body>
    </html>
  );
}
