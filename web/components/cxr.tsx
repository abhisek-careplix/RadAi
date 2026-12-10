"use client";

// Chest X-ray panels for the study page: the summary (priority, quality, tuberculosis, independent reader), the findings
// and the panel of pre-trained readers, each beside how it scored on our held-out test set.
import { useEffect, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { PriorityCallout } from "@/components/module";
import { CriticalResult, Priors, StudyFollowUps, Verdict } from "@/components/review";
import { Bar, GateToken, Section } from "@/components/ui";
import { findingName } from "@/lib/studies";
import { api, type Measured, type ModuleFinding, type Study } from "@/lib/api";
import { SCREENING } from "@/lib/features";

const CALL: Record<string, { color: "red" | "orange" | "green" | "gray"; bar: "error" | "warning" | "success" | "neutral" }> = {
  positive: { color: "red", bar: "error" }, indeterminate: { color: "orange", bar: "warning" },
  negative: { color: "green", bar: "success" }, unavailable: { color: "gray", bar: "neutral" },
};

export function CxrSummary({ study }: { study: Study }) {
  const r = study.analysis!.result!;
  const tb = r.tb;
  const so = r.second_opinion;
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

      <Section title="Suggested priority" aside={`Engine ${r.engine_version} · ${r.mode} mode`}>
        <PriorityCallout r={r} empty="No validated signal raised the priority." />
      </Section>

      <Section title="Image quality" aside={r.quality.status}>
        <Text type="body" color="secondary">
          {r.quality.status === "unchecked" ? r.quality.reason : `${r.quality.projection} view, quality ${r.quality.image_quality}. ${r.quality.reason}`}
        </Text>
      </Section>

      <Section title="Tuberculosis" aside={tb?.name}>
        {tb ? (
          <Card padding={4}>
            <VStack gap={3}>
              <HStack gap={2} vAlign="center">
                <StackItem size="fill"><Token color={CALL[tb.call].color} label={tb.call.charAt(0).toUpperCase() + tb.call.slice(1)} /></StackItem>
                <GateToken validated={tb.validated} />
              </HStack>
              <HStack gap={2} vAlign="end" wrap="wrap">
                <Text type="display-3">{tb.score.toFixed(2)}</Text>
                <Text type="supporting" color="secondary">
                  threshold {tb.threshold.toFixed(2)}{tb.band ? ` ± ${tb.band}` : ""} ({tb.operating_point?.replace("_", " ")})
                </Text>
              </HStack>
              <ProgressBar label="TB score" isLabelHidden value={tb.score * 100} max={100} variant={CALL[tb.call].bar}
                marks={[{ value: tb.threshold * 100, label: `threshold ${tb.threshold.toFixed(2)}` }]} />
              <Text type="supporting" color="secondary">
                Held-out test AUC {String(tb.metrics.test_auc ?? "–")} · external-site AUC {String(tb.metrics.external_auc ?? "–")}.
                A positive call means refer for confirmatory testing, never a diagnosis.
              </Text>
              {tb.gates && !tb.validated && (
                <Collapsible defaultIsOpen={false} trigger={<Text type="label">Why it is not cleared for clinical use</Text>}>
                  <List density="compact">
                    {[...tb.gates.licence_gate.reasons, ...tb.gates.performance_gate.reasons].map((x) => <ListItem key={x} label={<Text type="supporting">{x}</Text>} />)}
                  </List>
                </Collapsible>
              )}
              <Verdict item="Tuberculosis" what="the TB call" />
            </VStack>
          </Card>
        ) : <Text type="body" color="secondary">No TB model is available for this study.</Text>}
      </Section>

      {(r.disagreements.length > 0 || so) && (
        <Section title="Independent reader">
          {so && (
            <Text type="body" color="secondary">
              {so.model}: TB likelihood {so.tb_likelihood}/100{so.observed_findings.length ? ` · sees ${so.observed_findings.join(", ")}` : " · no abnormality seen"}.
            </Text>
          )}
          {r.disagreements.length > 0 && (
            <List density="compact" hasDividers>
              {r.disagreements.map((d, i) => (
                <ListItem key={i} label={<Text type="body">{d.detail}</Text>}
                  endContent={d.escalates ? <Token size="sm" color="red" label="Escalated" /> : <Token size="sm" color="gray" label="Noted" />} />
              ))}
            </List>
          )}
        </Section>
      )}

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
  const zs = r.observations.filter((o) => o.model === "medsiglip");
  const xr = r.observations.filter((o) => o.model === "torchxrayvision");
  const other = typeof r.verified?.other_findings === "string"
    ? r.verified.other_findings
    : (r.verified?.other_findings as { name: string }[] | undefined)?.map((f) => f.name).join(", ");
  return (
    <VStack gap={6}>
      <Section title="Verified findings" aside="what reports may say">
        <MetadataList columns="single" label={{ position: "start", width: 120 }}>
          <MetadataListItem label="Tuberculosis"><Text type="body">{r.verified?.tb_screening?.result || "–"}</Text></MetadataListItem>
          {r.verified?.tb_screening?.evidence_location?.length ? (
            <MetadataListItem label="Evidence in"><Text type="body">{r.verified.tb_screening.evidence_location.join(", ")}</Text></MetadataListItem>
          ) : null}
          <MetadataListItem label="Other findings"><Text type="body">{other || "None"}</Text></MetadataListItem>
        </MetadataList>
      </Section>
      {(r.findings?.length || 0) > 0 && <XraydarFindings findings={r.findings!} urgency={r.xraydar_urgency} />}
      {r.tb_shadow?.length > 0 && (
        <Section title="Shadow TB models" aside="logged for evaluation">
          <List density="compact" hasDividers>
            {r.tb_shadow.map((t) => (
              <ListItem key={t.model} label={t.name}
                endContent={<Text type="supporting" color="secondary">{t.score.toFixed(2)} / {t.threshold.toFixed(2)} · {t.flag ? "positive" : "negative"}</Text>} />
            ))}
          </List>
        </Section>
      )}
      <Section title="Unvalidated observations" aside="not used for priority or reports">
        {zs.length === 0 && xr.length === 0 && <Text type="body" color="secondary">None.</Text>}
        <VStack gap={3}>
          {zs.map((f) => <Bar key={"z" + f.name} name={`${f.name} · MedSigLIP zero-shot`} value={f.score} />)}
          {xr.slice(0, 8).map((f) => <Bar key={"x" + f.name} name={`${f.name} · TorchXRayVision`} value={f.score} threshold={0.5} />)}
        </VStack>
        <Text type="supporting" color="secondary">These come from models without a validated test set for the finding, and are shown for research only.</Text>
      </Section>
    </VStack>
  );
}

function XraydarFindings({ findings, urgency }: { findings: ModuleFinding[]; urgency?: string }) {
  const [all, setAll] = useState(false);
  const flagged = findings.filter((f) => f.flag);
  const shown = all ? findings : flagged.length ? flagged : findings.slice(0, 5);
  const urgent = urgency === "critical" ? "red" : urgency === "urgent" ? "orange" : "gray";
  return (
    <Section title="Findings · X-Raydar" aside={`${flagged.length} of ${findings.length} over threshold`}>
      <HStack gap={2} vAlign="center" wrap="wrap">
        {urgency && <Token size="sm" color={urgent} label={`Overall urgency: ${urgency}`} />}
        <GateToken validated={findings[0]?.validated} />
      </HStack>
      {flagged.length === 0 && !all && <Text type="body" color="secondary">No finding is over its threshold. Highest scores:</Text>}
      <VStack gap={3}>
        {shown.map((f) => (
          <VStack gap={1} key={f.name}>
            <Bar name={`${findingName(f.name)}${f.flag && f.urgency ? ` · ${f.urgency}` : ""}`} value={f.score} strong={f.flag}
              threshold={f.threshold} />
            {f.flag && <Verdict item={f.name} what={findingName(f.name)} />}
          </VStack>
        ))}
      </VStack>
      <HStack><Button size="sm" variant="ghost" label={all ? "Show fewer" : `Show all ${findings.length}`} onClick={() => setAll(!all)} /></HStack>
      {!findings[0]?.validated && (
        <Text type="supporting" color="secondary">
          X-Raydar has not passed the CarePlix findings gate, so its findings can only raise the priority. Academic, non-commercial licence.
        </Text>
      )}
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
  const zs = r.observations.find((o) => o.model === "medsiglip" && o.name.startsWith("Upper-lobe"));
  const lung = r.observations.filter((o) => o.model === "torchxrayvision").reduce((a, o) => Math.max(a, o.score), 0);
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
