import { ScreeningParked } from "@/components/parked";
import { SCREENING } from "@/lib/features";
import ScreeningsList from "./ScreeningsList";

// Phase 2: the screenings list renders only when the build switches screening on.
export default function Page() {
  return SCREENING ? <ScreeningsList /> : <ScreeningParked />;
}
