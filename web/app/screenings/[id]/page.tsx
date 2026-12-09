import { Suspense } from "react";
import ScreeningRecord, { RecordLoading } from "./ScreeningRecord";

// Next 16 (cacheComponents): the record reads the route params on the client, so it renders inside Suspense.
export default function Page() {
  return (
    <Suspense fallback={<RecordLoading />}>
      <ScreeningRecord />
    </Suspense>
  );
}
