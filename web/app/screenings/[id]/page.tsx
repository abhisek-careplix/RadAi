import { Suspense } from "react";
import ScreeningRecord from "./ScreeningRecord";

export default function Page() {
  return (
    <Suspense fallback={<div className="p-10 text-center text-ink-3">Loading…</div>}>
      <ScreeningRecord />
    </Suspense>
  );
}
