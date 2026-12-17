"use client";

/**
 * AI details: every piece of model information about one study, in one place, for the CarePlix team only (the tab is
 * not shown to a customer, and the API leaves these fields out of a customer's result).
 *
 * The engine (version, mode, registry), each output's model with its version, operating point, threshold, test
 * performance and gates, the research outputs that never set the priority (shadow TB models, zero-shot and other
 * unvalidated observations), the independent reader, the CT service's per-model notes, the evidence-map method, the
 * engine trace and the PACS write-back. Other tabs say what the AI found in clinical words; this says how.
 */
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { ModelPanel } from "@/components/cxr";
import { Bar, EngineBadge, GateToken, Section } from "@/components/ui";
import type { Json, ModuleFinding, Study } from "@/lib/api";

export const ENGINE_NAMES: Record<string, string> = {
  medsiglip: "MedSigLIP", "rad-dino": "RAD-DINO", torchxrayvision: "TorchXRayVision",
  "tb-head-medsiglip": "TB head · MedSigLIP", "tb-head-raddino": "TB head · RAD-DINO", "tb-head-xrv": "TB head · XRV",
  "medgemma-2-26b": "MedGemma 2 26B", "medgemma-2-e4b": "MedGemma 2 E4B", gemini: "Gemini (independent reader)",
};

const n2 = (v: unknown) => (typeof v === "number" ? v.toFixed(2) : "–");

function Gates({ reasons, perf, lic }: { reasons: string[]; perf?: boolean; lic?: boolean }) {
  return (
    <VStack gap={1}>
      <HStack gap={2} wrap="wrap">
        {perf != null && <Token size="sm" color={perf ? "green" : "orange"} label={`Performance gate ${perf ? "passed" : "not passed"}`} />}
        {lic != null && <Token size="sm" color={lic ? "green" : "orange"} label={`Licence gate ${lic ? "passed" : "not passed"}`} />}
      </HStack>
      {reasons.length > 0 && (
        <Collapsible defaultIsOpen={false} trigger={<Text type="supporting">Why ({reasons.length})</Text>}>
          <List density="compact">{reasons.map((x) => <ListItem key={x} label={<Text type="supporting">{x}</Text>} />)}</List>
        </Collapsible>
      )}
    </VStack>
  );
}

function FindingModel({ f }: { f: ModuleFinding }) {
  return (
    <ListItem align="start" label={<Text type="label">{f.name}</Text>}
      description={
        <VStack gap={1}>
          <Text type="supporting" color="secondary">
            {[f.model, f.version, `score ${n2(f.score)} against threshold ${n2(f.threshold)}`].filter(Boolean).join(" · ")}
          </Text>
          {f.detail && <Text type="supporting" color="secondary">{f.detail}</Text>}
          {f.gates && <Gates reasons={f.gates.reasons || []} perf={f.gates.performance_gate} lic={f.gates.licence_gate} />}
        </VStack>
      }
      endContent={<GateToken validated={f.validated} />} />
  );
}

export function AiDetails({ study, reload }: { study: Study; reload: () => void }) {
  const a = study.analysis;
  const r = a?.result;
  const isCxr = !study.module || study.module === "chest_xray";
  if (!r) {
    return a?.error ? (
      <Section title="Why the analysis stopped"><Text type="code">{a.error}</Text></Section>
    ) : <Text type="body" color="secondary">The AI has not finished this study.</Text>;
  }
  const tb = r.tb;
  const steps: Json[] = r.audit?.steps || [];
  const engines = Object.entries(r.engines || {});
  const meas = Object.entries(r.measurements || {});
  const zs = (r.observations || []).filter((o) => o.model === "medsiglip");
  const xr = (r.observations || []).filter((o) => o.model === "torchxrayvision");
  const raw = r.second_opinion?.observed_findings as unknown;
  const seen: string[] = Array.isArray(raw) ? raw.map(String) : raw ? [String(raw)] : [];

  return (
    <VStack gap={6}>
      <Text type="supporting" color="secondary">
        Internal: model information for the CarePlix team. Customers see the other tabs only, in clinical words.
      </Text>

      <Section title="Engine">
        <MetadataList columns="single" label={{ position: "start", width: 140 }}>
          <MetadataListItem label="Version"><Text type="body">{r.engine_version || "–"}</Text></MetadataListItem>
          <MetadataListItem label="Mode"><Text type="body">{r.mode || "–"}</Text></MetadataListItem>
          {r.audit?.registry_digest && <MetadataListItem label="Registry"><Text type="code">{r.audit.registry_digest}</Text></MetadataListItem>}
          {r.audit?.seconds != null && <MetadataListItem label="Analysis time"><Text type="body">{r.audit.seconds} s</Text></MetadataListItem>}
          <MetadataListItem label="PACS evidence map">
            <Text type="body">{r.pacs_writeback === true ? "Stored in the study as a series (visible in the full viewer)"
              : r.pacs_writeback === "already stored" ? "Already in the study (one per study)" : String(r.pacs_writeback ?? "Off")}</Text>
          </MetadataListItem>
        </MetadataList>
      </Section>

      {isCxr && tb && (
        <Section title="TB model" aside={tb.name}>
          <MetadataList columns="single" label={{ position: "start", width: 140 }}>
            <MetadataListItem label="Model"><Text type="body">{[tb.model, tb.version].filter(Boolean).join(" · ")}</Text></MetadataListItem>
            <MetadataListItem label="Operating point">
              <Text type="body">{tb.operating_point?.replace("_", " ")} · threshold {n2(tb.threshold)}{tb.band ? ` ± ${tb.band}` : ""}</Text>
            </MetadataListItem>
            <MetadataListItem label="Test performance">
              <Text type="body">Held-out AUC {String(tb.metrics?.test_auc ?? "–")} · external-site AUC {String(tb.metrics?.external_auc ?? "–")}</Text>
            </MetadataListItem>
            {tb.trained_on && <MetadataListItem label="Trained on"><Text type="body">{tb.trained_on}</Text></MetadataListItem>}
          </MetadataList>
          {tb.gates && <Gates reasons={[...tb.gates.licence_gate.reasons, ...tb.gates.performance_gate.reasons]}
            perf={tb.gates.performance_gate.passed} lic={tb.gates.licence_gate.passed} />}
        </Section>
      )}

      {isCxr && r.heatmap_source && (
        <Section title="Evidence map method"><Text type="body">{r.heatmap_source}</Text></Section>
      )}

      {isCxr && (r.second_opinion || (r.disagreements?.length || 0) > 0) && (
        <Section title="Independent reader" aside={r.second_opinion?.model}>
          {r.second_opinion && (
            <Text type="body" color="secondary">
              TB likelihood {r.second_opinion.tb_likelihood}/100
              {seen.length ? ` · sees ${seen.join(", ")}` : " · no abnormality seen"}.
              It also checks the view and image quality. It can only raise the priority.
            </Text>
          )}
          {(r.disagreements?.length || 0) > 0 && (
            <List density="compact" hasDividers>
              {r.disagreements!.map((d, i) => (
                <ListItem key={i} label={<Text type="body">{d.detail}</Text>} description={d.source}
                  endContent={d.escalates ? <Token size="sm" color="red" label="Escalated" /> : <Token size="sm" color="gray" label="Noted" />} />
              ))}
            </List>
          )}
        </Section>
      )}

      {(r.findings?.length || 0) > 0 && (
        <Section title={isCxr ? "Findings model" : "Finding models"}>
          <List hasDividers>{r.findings!.filter((f) => f.flag || !isCxr).slice(0, 12).map((f, i) => <FindingModel key={`${f.name}-${i}`} f={f} />)}</List>
          {isCxr && <Text type="supporting" color="secondary">Flagged findings only. Unflagged scores are on the Findings tab.</Text>}
        </Section>
      )}

      {meas.length > 0 && (
        <Section title="Measurement models">
          <List density="compact" hasDividers>
            {meas.map(([k, m]) => (
              <ListItem key={k} label={k} description={[m.model, m.detail].filter(Boolean).join(" · ") || undefined} />
            ))}
          </List>
        </Section>
      )}

      {isCxr && (r.tb_shadow?.length || 0) > 0 && (
        <Section title="Shadow TB models" aside="logged for evaluation, never used">
          <List density="compact" hasDividers>
            {r.tb_shadow!.map((x) => (
              <ListItem key={x.model} label={x.name}
                endContent={<Text type="supporting" color="secondary">{n2(x.score)} / {n2(x.threshold)} · {x.flag ? "positive" : "negative"}</Text>} />
            ))}
          </List>
        </Section>
      )}

      {isCxr && (zs.length > 0 || xr.length > 0) && (
        <Section title="Unvalidated observations" aside="never used for priority or reports">
          <VStack gap={3}>
            {zs.map((f) => <Bar key={"z" + f.name} name={`${f.name} · MedSigLIP zero-shot`} value={f.score} />)}
            {xr.slice(0, 8).map((f) => <Bar key={"x" + f.name} name={`${f.name} · TorchXRayVision`} value={f.score} threshold={0.5} />)}
          </VStack>
        </Section>
      )}

      {!isCxr && engines.length > 0 && (
        <Section title="CT and image models" aside="per-model notes and limits">
          <List density="compact" hasDividers>
            {engines.map(([id, e]) => (
              <ListItem key={id} align="start" label={ENGINE_NAMES[id] || id}
                description={<Text type="supporting" color="secondary">{[e.role, e.version, e.detail].filter(Boolean).join(" · ")}</Text>}
                endContent={
                  <HStack gap={2} vAlign="center">
                    {e.seconds != null && <Text type="supporting" color="secondary">{e.seconds} s</Text>}
                    <EngineBadge state={e.state} />
                  </HStack>
                } />
            ))}
          </List>
        </Section>
      )}

      {isCxr && <ModelPanel study={study} reload={reload} />}

      {steps.length > 0 && (
        <Section title="Engine trace" aside={`${r.audit?.seconds ?? "–"} s`}>
          <List density="compact" hasDividers>
            {steps.map((e, i) => (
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

      {a?.error && <Section title="Last error"><Text type="code">{a.error}</Text></Section>}
    </VStack>
  );
}
