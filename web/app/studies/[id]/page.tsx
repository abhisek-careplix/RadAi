import { Suspense } from "react";
import StudyView from "./StudyView";

export default function Page() {
  return (
    <Suspense fallback={<div className="p-10 text-center text-ink-3">Loading study…</div>}>
      <StudyView />
    </Suspense>
  );
}
