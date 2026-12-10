import { ScreeningParked } from "@/components/parked";
import { SCREENING } from "@/lib/features";
import ScreenWizard from "./ScreenWizard";

// Phase 2: the screening wizard renders only when the build switches screening on.
export default function Page() {
  return SCREENING ? <ScreenWizard /> : <ScreeningParked />;
}
