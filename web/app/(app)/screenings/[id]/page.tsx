import { Suspense } from "react";
import { ScreeningParked } from "@/components/parked";
import { SCREENING } from "@/lib/features";
import ScreeningRecord, { RecordLoading } from "./ScreeningRecord";

// Next 16 (cacheComponents): the record reads the route params on the client, so it renders inside Suspense.
// Phase 2: it renders only when the build switches screening on.
export default function Page() {
  if (!SCREENING) return <ScreeningParked />;
  return (
    <Suspense fallback={<RecordLoading />}>
      <ScreeningRecord />
    </Suspense>
  );
}
