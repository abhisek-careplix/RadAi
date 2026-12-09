"use client";

// The study's trail: which engines ran and how long they took, every action people took on it, and the PACS write-back.
import { useEffect, useState } from "react";
import { HStack, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { Text } from "@astryxdesign/core/Text";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { EngineBadge, Section } from "@/components/ui";
import { api, type Json, type Study } from "@/lib/api";

export const ENGINE_NAMES: Record<string, string> = {
  medsiglip: "MedSigLIP", "rad-dino": "RAD-DINO", torchxrayvision: "TorchXRayVision",
  "tb-head-medsiglip": "TB head · MedSigLIP", "tb-head-raddino": "TB head · RAD-DINO", "tb-head-xrv": "TB head · XRV",
  "medgemma-2-26b": "MedGemma 2 26B", "medgemma-2-e4b": "MedGemma 2 E4B", gemini: "Gemini (independent reader)",
};

export function Audit({ study }: { study: Study }) {
  const r = study.analysis?.result;
  const [log, setLog] = useState<Json[] | null>(null);
  useEffect(() => { api.audit(study.id).then(setLog).catch(() => setLog([])); }, [study.id, study.report_status]);
  return (
    <VStack gap={6}>
      {r && (
        <Section title="Engine trace" aside={`${r.audit?.seconds ?? "–"} s · registry ${r.audit?.registry_digest ?? ""}`}>
          <List density="compact" hasDividers>
            {(r.audit?.steps || []).map((e: Json, i: number) => (
              <ListItem key={i} align="start" label={ENGINE_NAMES[e.model] || e.model}
                description={<Text type="supporting" color="secondary">{[e.task, e.role, e.detail].filter(Boolean).join(" · ")}</Text>}
                endContent={
                  <HStack gap={2} vAlign="center">
                    {e.seconds != null && <Text type="supporting" color="secondary">{e.seconds} s</Text>}
                    <EngineBadge state={e.state} />
                  </HStack>
                } />
            ))}
          </List>
          {r.audit?.image_sha256 && <Text type="code" color="secondary">Image SHA-256 {r.audit.image_sha256}</Text>}
        </Section>
      )}
      <Section title="Activity">
        {log === null ? <Skeleton height={80} /> : log.length === 0 ? <Text type="body" color="secondary">No activity yet.</Text> : (
          <List density="compact" hasDividers>
            {log.map((e, i) => (
              <ListItem key={i} label={`${e.kind.replace(/_/g, " ").replace(/^./, (c: string) => c.toUpperCase())}`}
                description={e.actor}
                endContent={<Timestamp value={e.at} format="date_time" />} />
            ))}
          </List>
        )}
      </Section>
      {r && (
        <Section title="PACS">
          <Text type="body" color="secondary">
            {r.pacs_writeback === true ? "Evidence map stored in Orthanc as a research series (visible in OHIF)." : `Write-back: ${r.pacs_writeback ?? "off"}`}
          </Text>
        </Section>
      )}
    </VStack>
  );
}
