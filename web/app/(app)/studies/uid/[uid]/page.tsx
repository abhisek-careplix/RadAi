import { Suspense } from "react";
import BackFromViewer from "./BackFromViewer";

export default function Page() {
  return (
    <Suspense fallback={null}>
      <BackFromViewer />
    </Suspense>
  );
}
