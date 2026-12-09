"use client";

import { useEffect, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { Bar, GateToken, Section } from "@/components/ui";
import { api, MODULES, type FollowUp, type Result, type Study } from "@/lib/api";
import { clean, detail } from "@/lib/studies";

const FOLLOW_UP: Record<string, "blue" | "green" | "gray" | "default"> = { open: "blue", done: "green", dismissed: "gray" };

function value(m: { value: number }): string {
  if (typeof m.value !== "number") return String(m.value);
  if (Math.abs(m.value) < 1) return m.value.toFixed(3);
  return m.value.toFixed(m.value < 10 ? 1 : 0);
}

/** The suggested priority and every reason behind it, for any exam. */
export function PriorityCallout({ r, empty }: { r: Result; empty: string }) {
  const p = r.triage.priority;
  const status = p === "review first" ? "error" : p === "routine" ? "success" : "warning";
  return (
    <Banner status={status} collapsible={false}
      title={`${p.charAt(0).toUpperCase()}${p.slice(1)}`}
      description="Decision support only. The reading clinician decides; nothing is acted on automatically.">
      {r.triage.reasons.length ? (
        <List density="compact">
          {r.triage.reasons.map((x) => (
            <ListItem key={x} align="start" label={<Text type="body">{clean(x)}</Text>}
              description={detail(x) ? <Text type="supporting" color="secondary">{detail(x)}</Text> : undefined} />
          ))}
        </List>
      ) : <Text type="body" color="secondary">{empty}</Text>}
    </Banner>
  );
}

/** Summary for bone X-ray, head CT and chest CT studies: findings with gate status, measurements, follow-ups. */
export function ModuleSummary({ study }: { study: Study }) {
  const r = study.analysis!.result!;
  const findings = r.findings || [];
  const meas = Object.entries(r.measurements || {});
  const [fus, setFus] = useState<FollowUp[]>([]);
  useEffect(() => {
    api.followups().then((all) => setFus(all.filter((f) => f.study_id === study.id))).catch(() => {});
  }, [study.id]);

  return (
    <VStack gap={6}>
      <Section title="Suggested priority" aside={`${MODULES[r.module || ""] || r.module} · engine ${r.engine_version} · ${r.mode}`}>
        <PriorityCallout r={r} empty="No model flagged a finding." />
      </Section>

      <Section title="Findings" aside={findings.length ? `${findings.filter((f) => f.flag).length} of ${findings.length} flagged` : undefined}>
        {findings.length === 0 && <Text type="body" color="secondary">No model findings for this study.</Text>}
        <VStack gap={4}>
          {findings.map((f, i) => (
            <VStack gap={1} key={`${f.name}-${i}`}>
              <Bar
                name={[f.name, f.diameter_mm ? `${f.diameter_mm.toFixed(0)} mm` : "", f.volume_ml ? `${f.volume_ml.toFixed(1)} ml` : "", f.location || ""].filter(Boolean).join(" · ")}
                value={f.score} strong={f.flag} threshold={f.threshold}
                note={[`threshold ${f.threshold.toFixed(2)}`, f.model, f.detail].filter(Boolean).join(" · ")} />
              <GateToken validated={f.validated} />
            </VStack>
          ))}
        </VStack>
      </Section>

      {meas.length > 0 && (
        <Section title="Measurements">
          <List density="compact" hasDividers>
            {meas.map(([k, m]) => (
              <ListItem key={k} label={k} description={m.model || undefined}
                endContent={<Text type="label">{value(m)} {m.unit || ""}</Text>} />
            ))}
          </List>
        </Section>
      )}

      {(r.evidence?.length || 0) > 0 && (
        <Section title="Slices to look at" aside="open in OHIF to scroll to them">
          <List density="compact" hasDividers>
            {r.evidence!.slice(0, 8).map((e, i) => (
              <ListItem key={i} label={e.label} endContent={<Text type="supporting" color="secondary">slice {e.slice}</Text>} />
            ))}
          </List>
        </Section>
      )}

      {fus.length > 0 && (
        <Section title="Follow-ups" aside="managed in Track">
          <List density="compact" hasDividers>
            {fus.map((f) => (
              <ListItem key={f.id} label={f.title} description={[f.reason, f.source?.rule].filter(Boolean).join(" · ")}
                href="/track" endContent={<Token size="sm" color={FOLLOW_UP[f.status] || "default"} label={f.status} />} />
            ))}
          </List>
        </Section>
      )}

      {(r.notes?.length || 0) > 0 && (
        <Section title="Notes">
          <List density="compact">{r.notes!.map((n) => <ListItem key={n} label={n} />)}</List>
        </Section>
      )}
    </VStack>
  );
}
