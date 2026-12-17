"use client";

// Chest X-ray panels for the study page: the summary (priority, image quality, TB screening) and the findings, in
// clinical words for every reader; and the panel of pre-trained readers, which the AI details tab shows the CarePlix
// team (model information) beside how each scored on our held-out test set.
import { useEffect, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { PriorityCallout } from "@/components/module";
import { CriticalResult, Priors, StudyFollowUps, Verdict } from "@/components/review";
import { Bar, GateToken, InternalOnly, Section } from "@/components/ui";
import { findingName } from "@/lib/studies";
import { api, type Measured, type ModuleFinding, type Study } from "@/lib/api";
import { SCREENING } from "@/lib/features";

const QUALITY: Record<string, string> = { ok: "Adequate", limited: "Limited", reject: "Not suitable", unchecked: "Not checked" };

const CALL: Record<string, { color: "red" | "orange" | "green" | "gray"; bar: "error" | "warning" | "success" | "neutral" }> = {
  positive: { color: "red", bar: "error" }, indeterminate: { color: "orange", bar: "warning" },
  negative: { color: "green", bar: "success" }, unavailable: { color: "gray", bar: "neutral" },
};

export function CxrSummary({ study }: { study: Study }) {
  const r = study.analysis!.result!;
  const tb = r.tb;
  const sc = study.screening;
  return (
    <VStack gap={6}>
      <CriticalResult />
      {SCREENING && sc && (
        <Section title="Screening" aside={sc.site || undefined}>
          <List density="compact" hasDividers>
            <ListItem href={`/screenings/${sc.id}`}
              label={`${sc.person_ref || "Screened person"} · ${sc.intake.age ?? "?"} ${sc.intake.sex}`}
              description={<Text type="supporting" color="secondary">{sc.result.reasons.join(" · ")}</Text>}
              endContent={sc.cough?.primary && typeof sc.cough.models[sc.cough.primary]?.score === "number"
                ? <Token size="sm" color={sc.cough.counts_in_decision ? "green" : "gray"}
                  label={`Cough ${sc.cough.models[sc.cough.primary].score!.toFixed(2)}`} />
                : undefined} />
          </List>
        </Section>
      )}

      <Section title="Suggested priority"
        aside={<InternalOnly><Text type="supporting" color="secondary">Engine {r.engine_version} · {r.mode} mode</Text></InternalOnly>}>
        <PriorityCallout r={r} empty="Nothing the AI checks raised the priority." />
      </Section>

      <Section title="Image quality" aside={QUALITY[r.quality.status] || r.quality.status}>
        <Text type="body" color="secondary">
          {r.quality.status === "unchecked" ? "Not checked by the AI: confirm the view and image quality."
            : [`${r.quality.projection} view, ${r.quality.image_quality} quality.`, r.quality.reason].filter(Boolean).join(" ")}
        </Text>
      </Section>

      <Section title="TB screening" aside={<InternalOnly><Text type="supporting" color="secondary">{tb?.name}</Text></InternalOnly>}>
        {tb ? (
          <Card padding={4}>
            <VStack gap={3}>
              <HStack gap={2} vAlign="center">
                <StackItem size="fill"><Token color={CALL[tb.call].color} label={tb.call.charAt(0).toUpperCase() + tb.call.slice(1)} /></StackItem>
                <InternalOnly><GateToken validated={tb.validated} /></InternalOnly>
              </HStack>
              <HStack gap={2} vAlign="end" wrap="wrap">
                <Text type="display-3">{tb.score.toFixed(2)}</Text>
                <Text type="supporting" color="secondary">alert level {tb.threshold.toFixed(2)}</Text>
              </HStack>
              <ProgressBar label="TB score" isLabelHidden value={tb.score * 100} max={100} variant={CALL[tb.call].bar}
                marks={[{ value: tb.threshold * 100, label: `alert level ${tb.threshold.toFixed(2)}` }]} />
              <Text type="supporting" color="secondary">
                {tb.call === "indeterminate" ? "The score is close to the alert level: read this film carefully. " : ""}
                A positive result means refer for a confirmatory test; it is never a diagnosis.
              </Text>
              <Verdict item="Tuberculosis" what="the TB call" />
            </VStack>
          </Card>
        ) : <Text type="body" color="secondary">No TB result from the AI for this study: read it manually.</Text>}
      </Section>

      {r.report_parts?.patient_summary && (
        <Section title="For the patient" aside="draft">
          <Card variant="blue" padding={4}><Text type="body">{r.report_parts.patient_summary}</Text></Card>
        </Section>
      )}

      <StudyFollowUps />
      <Priors />
    </VStack>
  );
}

export function CxrFindings({ study }: { study: Study }) {
  const r = study.analysis!.result!;
  const other = typeof r.verified?.other_findings === "string"
    ? r.verified.other_findings
    : (r.verified?.other_findings as { name: string }[] | undefined)?.map((f) => findingName(f.name)).join(", ");
  return (
    <VStack gap={6}>
      <Section title="What the report may say" aside="the AI's flags, for the draft">
        <MetadataList columns="single" label={{ position: "start", width: 120 }}>
          <MetadataListItem label="TB screening"><Text type="body">{r.verified?.tb_screening?.result || "–"}</Text></MetadataListItem>
          {r.verified?.tb_screening?.evidence_location?.length ? (
            <MetadataListItem label="Evidence in"><Text type="body">{r.verified.tb_screening.evidence_location.join(", ")}</Text></MetadataListItem>
          ) : null}
          <MetadataListItem label="Other findings"><Text type="body">{other || "None flagged"}</Text></MetadataListItem>
        </MetadataList>
      </Section>
      {(r.findings?.length || 0) > 0 && <OtherFindings findings={r.findings!} urgency={r.xraydar_urgency} />}
    </VStack>
  );
}

function OtherFindings({ findings, urgency }: { findings: ModuleFinding[]; urgency?: string }) {
  const [all, setAll] = useState(false);
  const flagged = findings.filter((f) => f.flag);
  const shown = all ? findings : flagged.length ? flagged : findings.slice(0, 5);
  const urgent = urgency === "critical" ? "red" : urgency === "urgent" ? "orange" : "gray";
  return (
    <Section title="Other findings" aside={`${flagged.length} of ${findings.length} flagged`}>
      <InternalOnly>
        <HStack gap={2} vAlign="center" wrap="wrap">
          {urgency && <Token size="sm" color={urgent} label={`Overall urgency: ${urgency}`} />}
          <GateToken validated={findings[0]?.validated} />
        </HStack>
      </InternalOnly>
      {flagged.length === 0 && !all && <Text type="body" color="secondary">Nothing flagged. Highest scores:</Text>}
      <VStack gap={3}>
        {shown.map((f) => (
          <VStack gap={1} key={f.name}>
            <Bar name={`${findingName(f.name)}${f.flag && f.urgency ? ` · ${f.urgency}` : ""}`} value={f.score} strong={f.flag}
              threshold={f.threshold} />
            {f.flag && <Verdict item={f.name} what={findingName(f.name)} />}
          </VStack>
        ))}
      </VStack>
      {findings.length > shown.length || all ? (
        <HStack><Button size="sm" variant="ghost" label={all ? "Show fewer" : `Show all ${findings.length}`} onClick={() => setAll(!all)} /></HStack>
      ) : null}
    </Section>
  );
}

function measured(m?: Measured): string {
  if (!m || m.auc == null) return "Not yet measured on our test set";
  const parts = [`AUC ${m.auc.toFixed(2)}${m.auc_ci ? ` (${m.auc_ci[0].toFixed(2)}–${m.auc_ci[1].toFixed(2)})` : ""}`];
  if (m.sensitivity != null && m.specificity != null) parts.push(`sens ${(m.sensitivity * 100).toFixed(0)}% / spec ${(m.specificity * 100).toFixed(0)}%`);
  if (m.coverage && m.coverage !== `${m.n}/${m.n}`) parts.push(`${m.coverage} images`);
  return `On our test set: ${parts.join(" · ")}`;
}

const ROLE: Record<string, "green" | "blue" | "gray"> = { decides: "green", escalates: "blue", "research only": "gray" };

function Reader({ name, role, opinion, m, action }: { name: string; role: string; opinion: React.ReactNode; m?: Measured; action?: React.ReactNode }) {
  return (
    <ListItem align="start" label={<Text type="label">{name}</Text>}
      description={
        <VStack gap={1}>
          <Text type="body">{opinion}</Text>
          <Text type="supporting" color="secondary">{measured(m)}</Text>
          {action && <HStack>{action}</HStack>}
        </VStack>
      }
      endContent={<Token size="sm" color={ROLE[role] || "gray"} label={role} />} />
  );
}

export function ModelPanel({ study, reload }: { study: Study; reload: () => void }) {
  const r = study.analysis!.result!;
  const [info, setInfo] = useState<{ readers: { id: string; name: string; measured: Measured }[]; measured: Record<string, Measured> } | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api.panel().then(setInfo).catch((e) => setErr(e.message)); }, []);
  const tbKey = (m?: string) => (m ? m.replace("tb-head-", "tb_head_") : "");
  const zs = (r.observations || []).find((o) => o.model === "medsiglip" && o.name.startsWith("Upper-lobe"));
  const lung = (r.observations || []).filter((o) => o.model === "torchxrayvision").reduce((a, o) => Math.max(a, o.score), 0);
  async function run(reader: string) {
    setErr("");
    try { await api.runPanel(study.id, reader); reload(); } catch (e) { setErr((e as Error).message); }
  }
  return (
    <VStack gap={4}>
      <VStack gap={1}>
        <Heading level={3}>Every model&apos;s read of this image</Heading>
        <Text type="supporting" color="secondary">
          Only the TB model marked &ldquo;decides&rdquo; sets the suggested priority, and the independent reader can only raise it.
          The rest are shown for comparison, each beside how it scored on our 160 held-out X-rays.
        </Text>
      </VStack>
      {err && <Banner status="error" title="The panel could not run" description={err} />}
      <List hasDividers>
        {r.tb && (
          <Reader name={r.tb.name || "TB model"} role="decides" m={info?.measured[tbKey(r.tb.model)]}
            opinion={`TB score ${r.tb.score.toFixed(2)} against threshold ${r.tb.threshold.toFixed(2)}: ${r.tb.call}`} />
        )}
        {r.second_opinion && (
          <Reader name={`Gemini · ${r.second_opinion.model}`} role="escalates" m={info?.measured.gemini}
            opinion={`TB likelihood ${r.second_opinion.tb_likelihood}/100 · ${r.second_opinion.observed_findings.slice(0, 3).join(", ") || "no abnormality seen"}`} />
        )}
        {r.tb_shadow?.map((t) => (
          <Reader key={t.model} name={t.name} role="research only" m={info?.measured[tbKey(t.model)]}
            opinion={`TB score ${t.score.toFixed(2)} against ${t.threshold.toFixed(2)}: ${t.flag ? "positive" : "negative"}`} />
        ))}
        {zs && (
          <Reader name="MedSigLIP zero-shot (TB pattern prompt)" role="research only" m={info?.measured.medsiglip}
            opinion={`Preference for "upper-lobe opacity or cavitation": ${zs.score.toFixed(2)}`} />
        )}
        {lung > 0 && (
          <Reader name="TorchXRayVision (strongest lung finding)" role="research only" m={info?.measured.xrv_abnormal}
            opinion={`Highest lung-finding score ${lung.toFixed(2)} (its operating point is 0.50)`} />
        )}
        {info?.readers.map((rd) => {
          const p = r.panel?.[rd.id];
          return (
            <Reader key={rd.id} name={rd.name} role="research only" m={rd.measured}
              opinion={!p ? "Not asked yet"
                : p.status === "running" ? "Reading… CPU models can take a minute or two"
                  : p.status === "failed" ? `Failed: ${p.detail}`
                    : `TB likelihood ${p.tb_likelihood}/100 · ${p.key_finding} (${p.seconds}s)`}
              action={<Button size="sm" variant="secondary" label={p ? "Ask again" : `Ask ${rd.name}`}
                isLoading={p?.status === "running"} isDisabled={p?.status === "running"} onClick={() => run(rd.id)} />} />
          );
        })}
      </List>
    </VStack>
  );
}
