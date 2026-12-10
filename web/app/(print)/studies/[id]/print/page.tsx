import type { Metadata } from "next";
import { Suspense } from "react";
import { PrintReport } from "@/components/print-report";

export const metadata: Metadata = { title: "Report · CarePlix RadAI" };

export default function Page() {
  return (
    <Suspense fallback={null}>
      <PrintReport />
    </Suspense>
  );
}
