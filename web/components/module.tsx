"use client";

import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { HStack, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { CriticalResult, Priors, StudyFollowUps, useReview, Verdict } from "@/components/review";
import { Bar, GateToken, InternalOnly, Section } from "@/components/ui";
import type { ModuleFinding, Result, Study } from "@/lib/api";
import { clean, detail } from "@/lib/studies";

/** The verdict key for a finding: its name, and its location when one finding type can appear more than once. */
export const findingItem = (f: ModuleFinding) => `${f.name}${f.location ? ` · ${f.location}` : ""}`.slice(0, 160);

function value(m: { value: number }): string {
  if (typeof m.value !== "number") return String(m.value);
  if (Math.abs(m.value) < 1) return m.value.toFixed(3);
  return m.value.toFixed(m.value < 10 ? 1 : 0);
}

/** The suggested priority and every reason behind it, for any exam, with the reader's verdict on it. */
export function PriorityCallout({ r, empty }: { r: Result; empty: string }) {
  const p = r.triage.priority;
  const status = p === "review first" ? "error" : p === "routine" ? "success" : "warning";
  const notes = r.triage.notes || [];
  return (
    <VStack gap={2}>
      <Banner status={status} collapsible={false}
        title={`${p.charAt(0).toUpperCase()}${p.slice(1)}${r.triage.critical && p === "review first" ? " · time-critical finding" : ""}`}
        description="Decision support only. The reading clinician decides; nothing is acted on automatically.">
        {r.triage.reasons.length ? (
          <List density="compact">
            {r.triage.reasons.map((x) => (
              <ListItem key={x} align="start" label={<Text type="body">{clean(x)}</Text>}
                description={detail(x) ? <Text type="supporting" color="secondary">{detail(x)}</Text> : undefined} />
            ))}
          </List>
        ) : <Text type="body" color="secondary">{empty}</Text>}
        {notes.length > 0 && (
          <InternalOnly><Text type="supporting" color="secondary">Model status: {notes.join(" ")}</Text></InternalOnly>
        )}
      </Banner>
      <Verdict item="priority" what="the suggested priority" />
    </VStack>
  );
}

/** Summary for bone X-ray, head CT and chest CT studies: findings with gate status, measurements, follow-ups. */
export function ModuleSummary({ study }: { study: Study }) {
  const r = study.analysis!.result!;
  const rv = useReview();
  const show = rv?.showSlice;
  const findings = r.findings || [];
  const meas = Object.entries(r.measurements || {});

  return (
    <VStack gap={6}>
      <CriticalResult />
      <Section title="Suggested priority"
        aside={<InternalOnly><Text type="supporting" color="secondary">Engine {r.engine_version} · {r.mode} mode</Text></InternalOnly>}>
        <PriorityCallout r={r} empty="Nothing the AI checks raised the priority." />
      </Section>

      <Section title="Findings" aside={findings.length ? `${findings.filter((f) => f.flag).length} of ${findings.length} flagged` : undefined}>
        {findings.length === 0 && <Text type="body" color="secondary">No AI findings for this study.</Text>}
        <VStack gap={4}>
          {findings.map((f, i) => (
            <VStack gap={1} key={`${f.name}-${i}`}>
              <Bar
                name={[f.name, f.diameter_mm ? `${f.diameter_mm.toFixed(0)} mm` : "", f.volume_ml ? `${f.volume_ml.toFixed(1)} ml` : "", f.location || ""].filter(Boolean).join(" · ")}
                value={f.score} strong={f.flag} threshold={f.threshold}
                note={`alert level ${f.threshold.toFixed(2)}`} />
              <HStack gap={2} vAlign="center" wrap="wrap">
                <InternalOnly><GateToken validated={f.validated} /></InternalOnly>
                {show && f.flag && typeof f.slice === "number" && (
                  <Button size="sm" variant="secondary" label={`Show on slice ${f.slice + 1}`} onClick={() => show(f.slice!)} />
                )}
              </HStack>
              {f.flag && <Verdict item={findingItem(f)} what={f.name} />}
            </VStack>
          ))}
        </VStack>
      </Section>

      {meas.length > 0 && (
        <Section title="Measurements">
          <List density="compact" hasDividers>
            {meas.map(([k, m]) => (
              <ListItem key={k} label={k}
                endContent={<Text type="label">{value(m)} {m.unit || ""}</Text>} />
            ))}
          </List>
        </Section>
      )}

      {(r.evidence?.length || 0) > 0 && (
        <Section title="Slices to look at" aside={show ? "select one to show it" : "open the full viewer to scroll to them"}>
          <List density="compact" hasDividers>
            {r.evidence!.slice(0, 8).map((e, i) => (
              <ListItem key={i} label={e.label} onClick={show ? () => show(e.slice) : undefined}
                endContent={<Text type="supporting" color="secondary">slice {e.slice + 1}</Text>} />
            ))}
          </List>
        </Section>
      )}

      <StudyFollowUps />
      <Priors />

      {(r.notes?.length || 0) > 0 && (
        <Section title="Notes">
          <List density="compact">{r.notes!.map((n) => <ListItem key={n} label={n} />)}</List>
        </Section>
      )}
    </VStack>
  );
}
