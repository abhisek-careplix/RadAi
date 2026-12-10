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

const OUTPUT = (item: string) => (item === "priority" ? "the suggested priority" : item === "Tuberculosis" ? "the TB call" : item);

/** One activity row in plain words: what happened, with the detail that matters. */
function activity(kind: string, p: Json): string {
  switch (kind) {
    case "uploaded": return `Uploaded${p.filename ? `: ${p.filename}` : ""}`;
    case "analysis_completed": return "AI analysis finished";
    case "analysis_failed": return `AI analysis failed${p.error ? `: ${p.error}` : ""}`;
    case "analysis_requeued": return "AI analysis restarted";
    case "followup_suggested": return p.title ? `AI suggested a follow-up: ${p.title}` : "Put a follow-up back to To accept";
    case "followup_recommended": return `Recommended a follow-up: ${p.title} (${p.urgency})`;
    case "followup_open": return "Accepted a follow-up";
    case "followup_done": return `Completed a follow-up${p.result ? `: ${p.result}` : ""}`;
    case "followup_dismissed": return "Dismissed a follow-up";
    case "ai_feedback":
      return p.verdict === "agree" ? `Agreed with ${OUTPUT(p.item)}`
        : p.verdict === "disagree" ? `Disagreed with ${OUTPUT(p.item)}` : `Cleared the verdict on ${OUTPUT(p.item)}`;
    case "critical_result_communicated":
      return `Critical result passed to ${p.to}${p.role ? ` (${p.role})` : ""} by ${p.method}`;
    case "report_saved": return "Saved the report draft";
    case "report_reviewed": return "Signed the report";
    case "report_addendum": return `Signed addendum ${p.number ?? ""}`.trim();
    case "panel_read": return "Asked another model for an independent read";
    case "archived": return `Removed from the worklist${p.reason ? `: ${p.reason}` : ""}`;
    case "restored": return "Restored to the worklist";
    default: return kind.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  }
}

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
              <ListItem key={i} align="start" label={<Text type="body">{activity(e.kind, e.payload || {})}</Text>}
                description={[e.actor, e.payload?.note].filter(Boolean).join(" · ")}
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
