"use client";

import { Card } from "@astryxdesign/core/Card";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import type { Screening } from "@/lib/api";

/** The cough result for one screening: how many coughs were heard, the model score and whether it counts. */
export function CoughSummary({ s }: { s: Screening }) {
  const c = s.cough;
  if (!c) return <Text type="supporting" color="secondary">No cough recording.</Text>;
  const p = c.primary ? c.models[c.primary] : null;
  const scored = p && typeof p.score === "number" ? p : null;
  return (
    <Card padding={4}>
      <VStack gap={3}>
        <HStack gap={2} vAlign="center" wrap="wrap">
          <StackItem size="fill">
            <Text type="label">Cough analysis</Text>
          </StackItem>
          <Text type="supporting" color="secondary">Google HeAR · CarePlix cough head</Text>
        </HStack>
        <Text color="secondary">
          {c.quality.coughs} coughs heard{c.quality.ok ? "" : " · recording quality low"}
        </Text>
        {scored ? (
          <VStack gap={2}>
            <ProgressBar label={scored.name} value={scored.score!} max={1} hasValueLabel
              formatValueLabel={(v) => v.toFixed(2)} />
            <HStack gap={2} vAlign="center" wrap="wrap">
              <Token size="sm" color={c.counts_in_decision ? "green" : "gray"}
                label={c.counts_in_decision ? "Validated" : "Research only"} />
              <Text type="supporting" color="secondary">
                {c.counts_in_decision ? "Can add people to the X-ray list" : "Not used in the suggestion"}
              </Text>
            </HStack>
          </VStack>
        ) : (
          <Text type="supporting" color="secondary">
            {c.embedding?.detail || c.gate_reasons?.[0] || "No trained cough model yet"}
          </Text>
        )}
      </VStack>
    </Card>
  );
}
