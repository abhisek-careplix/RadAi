import { Suspense } from "react";
import StudyView from "./StudyView";

export default function Page() {
  // StudyView shows its own skeleton while the study loads
  return (
    <Suspense fallback={null}>
      <StudyView />
    </Suspense>
  );
}
