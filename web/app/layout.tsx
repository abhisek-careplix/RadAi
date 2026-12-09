import type { Metadata } from "next";
import { AppFrame } from "@/components/shell";
import { Providers } from "./providers";
import "./globals.css";

export const metadata: Metadata = {
  title: "CarePlix RadAI",
  description: "AI triage for chest X-ray, head CT, chest CT and bone X-ray (research prototype, not for clinical use)",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      <body>
        <Providers>
          <AppFrame>{children}</AppFrame>
        </Providers>
      </body>
    </html>
  );
}
