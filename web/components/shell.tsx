"use client";

import { Suspense } from "react";
import { usePathname } from "next/navigation";
import { AppShell } from "@astryxdesign/core/AppShell";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { IconButton } from "@astryxdesign/core/IconButton";
import { HStack } from "@astryxdesign/core/Layout";
import { NavIcon } from "@astryxdesign/core/NavIcon";
import { SideNav, SideNavItem, SideNavSection } from "@astryxdesign/core/SideNav";
import { Switch } from "@astryxdesign/core/Switch";
import { Text } from "@astryxdesign/core/Text";
import { TopNav, TopNavHeading } from "@astryxdesign/core/TopNav";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import {
  Activity,
  ChartColumn,
  ClipboardList,
  Info,
  ListTodo,
  Layers,
  LogOut,
  Smartphone,
  Users,
} from "lucide-react";
import { SCREENING } from "@/lib/features";
import { chooseAudience, useAudience, useMe } from "@/lib/me";

type NavSection = { section: string; items: { href: string; label: string; icon: typeof ListTodo }[] };

/** Where each page sits in the navigation; the longest matching prefix wins. Screening is Phase 2 (off by default).
 * The AI models pages are model information, for the CarePlix team only; everyone gets "About the AI". */
function navFor(internal: boolean): NavSection[] {
  return [
    { section: "Read", items: [{ href: "/", label: "Worklist", icon: ListTodo }] },
    ...(SCREENING ? [{
      section: "Screen (Phase 2)",
      items: [
        { href: "/screen", label: "New screening", icon: Smartphone },
        { href: "/screenings", label: "Screenings", icon: Users },
      ],
    }] : []),
    { section: "Follow up", items: [{ href: "/track", label: "Follow-ups", icon: ClipboardList }] },
    ...(internal ? [{
      section: "AI models (internal)",
      items: [
        { href: "/accuracy", label: "Accuracy", icon: ChartColumn },
        { href: "/engines", label: "Model registry", icon: Layers },
      ],
    }] : []),
    { section: "About", items: [{ href: "/about", label: "About the AI", icon: Info }] },
  ];
}

function active(pathname: string): string {
  if (pathname.startsWith("/studies")) return "/";
  const all = navFor(true).flatMap((s) => s.items.map((i) => i.href));
  return all.filter((h) => h === "/" ? pathname === "/" : pathname.startsWith(h)).sort((a, b) => b.length - a.length)[0] ?? "/";
}

/** A CarePlix account can read as a customer (for demos) or see the AI details (internal). */
function ViewSwitch() {
  const view = useAudience();
  if (!view?.canSwitch) return null;
  return (
    <Switch label="Customer view" size="sm" value={view.audience === "customer"}
      onChange={(on) => chooseAudience(on ? "customer" : "internal")} />
  );
}

function Account() {
  const { email, loaded } = useMe();
  const isNarrow = useMediaQuery("(max-width: 640px)");
  if (!loaded) return null;
  if (!email) return <Text type="supporting" color="secondary">Not signed in (local)</Text>;
  // a full page load, not client navigation: Google sign-in must see the request to clear its cookie
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- handled by Google sign-in, not a Next page
  const signOut = () => window.location.assign("/?gcp-iap-mode=CLEAR_LOGIN_COOKIE");
  if (isNarrow) {
    return <IconButton variant="ghost" size="sm" label={`Sign out ${email}`} tooltip={`Signed in as ${email}. Sign out`}
      icon={<LogOut size={16} aria-hidden />} onClick={signOut} />;
  }
  return (
    <HStack gap={3} vAlign="center">
      <ViewSwitch />
      <Text type="supporting" color="secondary">{email}</Text>
      <Button label="Sign out" variant="ghost" size="sm" icon={<LogOut size={14} aria-hidden />} onClick={signOut} />
    </HStack>
  );
}

function Nav({ current }: { current: string | null }) {
  const view = useAudience();
  return (
    <SideNav collapsible>
      {navFor(view?.audience === "internal").map((s) => (
        <SideNavSection key={s.section} title={s.section}>
          {s.items.map((i) => (
            <SideNavItem key={i.href} label={i.label} icon={i.icon} href={i.href} isSelected={current === i.href} />
          ))}
        </SideNavSection>
      ))}
    </SideNav>
  );
}

/** The nav with the current page selected; the URL is only known at request time, so it streams in. */
function CurrentNav() {
  return <Nav current={active(usePathname())} />;
}

export function AppFrame({ children }: { children: React.ReactNode }) {
  return (
    <AppShell
      variant="wash"
      banner={
        <Banner
          status="warning"
          container="section"
          title="Research prototype, not a medical device"
          description="Decision support only: a qualified clinician reviews every study. Use de-identified data."
        />
      }
      topNav={
        <TopNav
          label="CarePlix RadAI"
          heading={
            <TopNavHeading heading="CarePlix RadAI" headingHref="/" logo={<NavIcon icon={<Activity size={16} aria-hidden />} />} />
          }
          endContent={<Account />}
        />
      }
      sideNav={<Suspense fallback={<Nav current={null} />}><CurrentNav /></Suspense>}>
      {children}
    </AppShell>
  );
}
