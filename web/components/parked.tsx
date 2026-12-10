/**
 * Community screening is parked for Phase 2. Unless the build switches it on (NEXT_PUBLIC_FEATURE_SCREENING=1),
 * every screening page shows this instead and points back to the worklist.
 */
import { Button } from "@astryxdesign/core/Button";
import { Center } from "@astryxdesign/core/Center";
import { EmptyState } from "@astryxdesign/core/EmptyState";

export function ScreeningParked() {
  return (
    <Center height="100%" padding={6}>
      <EmptyState
        headingLevel={1}
        title="Community screening is coming in Phase 2"
        description="RadAI is a reading tool for radiologists today. Screening people with symptoms and coughs on a phone is parked for a later phase."
        actions={<Button label="Go to the worklist" variant="primary" href="/" />}
      />
    </Center>
  );
}
