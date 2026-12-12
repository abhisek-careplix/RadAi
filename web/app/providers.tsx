"use client";

import Link from "next/link";
import type { AnchorHTMLAttributes, Ref } from "react";
import { LayerProvider } from "@astryxdesign/core/Layer";
import { LinkProvider } from "@astryxdesign/core/Link";
import { Theme } from "@astryxdesign/core/theme";
import { defaultThemeSlug, themes } from "@/src/astryx-themes";

/** Paths this app serves that are not app pages: the PACS and its OHIF viewer, and the API (files, downloads). */
const NOT_A_PAGE = /^\/(orthanc|api)(\/|\?|$)/;

/** Whether a link is one of this app's pages, so the Next.js router can open it in place. */
export function isAppPage(href: string): boolean {
  return href.startsWith("/") && !href.startsWith("//") && !NOT_A_PAGE.test(href);
}

/** Astryx links go through the Next.js router only for the app's own pages. OHIF (served by the PACS through
 * /orthanc), API files and other sites are plain links: the router would otherwise fetch them as app pages
 * (`?_rsc=`) and the viewer would never open. */
function AppLink({ href, ref, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement> & { href?: string; ref?: Ref<HTMLAnchorElement> }) {
  const to = href ?? "";
  return isAppPage(to) ? <Link ref={ref} href={to} {...rest} /> : <a ref={ref} href={to} {...rest} />;
}

/** Astryx CarePlix theme (light and dark follow the system), one themed layer host for toasts, and Next.js routing for every Astryx link to an app page. */
export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <Theme theme={themes[defaultThemeSlug]}>
      <LayerProvider>
        <LinkProvider component={AppLink}>{children}</LinkProvider>
      </LayerProvider>
    </Theme>
  );
}
