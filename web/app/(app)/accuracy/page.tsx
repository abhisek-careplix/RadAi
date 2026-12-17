"use client";

/**
 * Accuracy (Astryx `dashboard-scorecard`): a scorecard of every module against its target, then the TB chest X-ray
 * engines (table, ROC, WHO targets), the TB head candidates at both operating points, the module benchmarks, and
 * last how often readers agree with the AI in use (loaded on its own, so it shows even if the results do not).
 * Every number is read from /api/accuracy as the evaluation wrote it. Module benchmarks (engines carrying a
 * `benchmark` key) are kept out of the TB table and shown in their own section.
 */
import { useEffect, useMemo, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Card } from "@astryxdesign/core/Card";
import { Grid } from "@astryxdesign/core/Grid";
import { HStack, Layout, LayoutContent, LayoutHeader, StackItem, VStack } from "@astryxdesign/core/Layout";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import {
  Table,
  pixel,
  proportional,
  useTableSortable,
  useTableSortableState,
  type TableColumn,
} from "@astryxdesign/core/Table";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { ReaderAgreement } from "@/components/accuracy-agreement";
import { ModuleBenchmarks, MODULE_ORDER, datasetLine, type Bench } from "@/components/accuracy-modules";
import { ROC_COLORS, RocChart, Swatch, type Curve } from "@/components/accuracy-roc";
import { TeamOnlyPage } from "@/components/ui";
import { type Json, api, pct } from "@/lib/api";

type Point = {
  threshold: number; sensitivity: number; specificity: number; ppv: number | null; npv: number;
  sensitivity_ci: [number, number]; specificity_ci: [number, number]; meets_who_minimal: boolean;
  tp: number; fn: number; tn: number; fp: number;
};

type Eng = {
  label: string;
  coverage?: string;
  n: number;
  positives: number;
  auc?: number;
  auc_ci?: [number, number];
  spec_at_90_sens?: number;
  roc?: [number, number][];
  at_threshold?: Point;
  calibration?: { brier: number; ece: number };
  benchmark?: string;
};

type EngineRow = Record<string, unknown> & {
  id: string; label: string; color?: string; n: number; detail: string; isRule: boolean;
  auc?: number; aucCi?: [number, number]; at?: Point; spec90?: number;
};

const WHO_FALLBACK = { minimal: { sensitivity: 0.9, specificity: 0.7 }, optimal: { sensitivity: 0.95, specificity: 0.8 } };

const ci = (c?: [number, number]) => (c ? `${pct(c[0])}–${pct(c[1])}` : "");
const missingLast = (a?: number, b?: number) => (a ?? -Infinity) - (b ?? -Infinity);

function Figure({ value, sub }: { value: string; sub?: string }) {
  return (
    <VStack gap={0}>
      <Text type="body" hasTabularNumbers>{value}</Text>
      {sub && <Text type="supporting" color="secondary" hasTabularNumbers>{sub}</Text>}
    </VStack>
  );
}

function Verdict({ ok, yes, no }: { ok: boolean; yes: string; no: string }) {
  return (
    <HStack gap={2} vAlign="center">
      <StatusDot variant={ok ? "success" : "error"} label={ok ? yes : no} />
      <Text type="body">{ok ? yes : no}</Text>
    </HStack>
  );
}

function SectionHeading({ title, hint }: { title: string; hint?: string }) {
  return (
    <VStack gap={1}>
      <Heading level={2}>{title}</Heading>
      {hint && <Text type="body" color="secondary">{hint}</Text>}
    </VStack>
  );
}

// ============= SCORECARD =============

function Tile({ module, value, caption, status }: {
  module: string; value: string; caption: string;
  status: { variant: "success" | "warning" | "error" | "neutral"; text: string };
}) {
  return (
    <Card padding={5}>
      <VStack gap={2}>
        <Text type="label" color="secondary">{module}</Text>
        <Heading level={2} accessibilityLevel={3}>{value}</Heading>
        <Text type="supporting" color="secondary">{caption}</Text>
        <HStack gap={2} vAlign="center">
          <StatusDot variant={status.variant} label={status.text} />
          <Text type="supporting">{status.text}</Text>
        </HStack>
      </VStack>
    </Card>
  );
}

function Scorecard({ rule, who, benchmarks }: { rule?: Eng; who: typeof WHO_FALLBACK; benchmarks: Bench[] }) {
  const t = rule?.at_threshold;
  return (
    <Grid columns={{ minWidth: 200, max: 5 }} gap={3}>
      {t && rule && (
        <Tile module="TB on chest X-ray" value={`${pct(t.sensitivity, 1)} / ${pct(t.specificity, 1)}`}
          caption={`Sensitivity / specificity of the engine rule, n=${rule.n}. WHO minimal: ≥${pct(who.minimal.sensitivity)} / ≥${pct(who.minimal.specificity)}.`}
          status={t.meets_who_minimal
            ? { variant: "success", text: "Meets the WHO minimal target" }
            : { variant: "error", text: "Below the WHO minimal target" }} />
      )}
      {benchmarks.filter((b) => b.headline?.value != null).map((b) => {
        const v = b.headline.value!;
        const cv = b.headline.comparator_value;
        return (
          <Tile key={b.benchmark} module={b.title} value={v.toFixed(3)}
            caption={`CarePlix ${b.headline.metric} · ${datasetLine(b)}`}
            status={cv == null
              ? { variant: "neutral", text: `No published ${b.comparator?.name ?? "comparator"} figure` }
              : v >= cv
                ? { variant: "success", text: `Above ${b.comparator?.name} (${cv.toFixed(3)} published)` }
                : { variant: "warning", text: `Below ${b.comparator?.name} (${cv.toFixed(3)} published)` }} />
        );
      })}
    </Grid>
  );
}

// ============= TB ENGINES =============

function EnginesTable({ rows, rule }: { rows: EngineRow[]; rule: EngineRow | null }) {
  const { sortedData, sortConfig } = useTableSortableState<EngineRow>({
    data: rows,
    comparators: {
      label: (a, b) => a.label.localeCompare(b.label),
      auc: (a, b) => missingLast(a.auc, b.auc),
      sensitivity: (a, b) => missingLast(a.at?.sensitivity, b.at?.sensitivity),
      specificity: (a, b) => missingLast(a.at?.specificity, b.at?.specificity),
      spec90: (a, b) => missingLast(a.spec90, b.spec90),
      who: (a, b) => Number(a.at?.meets_who_minimal ?? -1) - Number(b.at?.meets_who_minimal ?? -1),
    },
  });
  const sortable = useTableSortable<EngineRow>(sortConfig);
  const columns: TableColumn<EngineRow>[] = [
    {
      key: "label", header: "Engine", width: proportional(2), sortable: true,
      renderCell: (e) => (
        <HStack gap={2} vAlign="start">
          {e.color ? <Swatch color={e.color} /> : e.isRule ? <Swatch color="var(--color-text-secondary)" isPoint /> : null}
          <VStack gap={0}>
            <Text type="body" weight="medium">{e.label}</Text>
            <Text type="supporting" color="secondary">{e.detail}</Text>
          </VStack>
        </HStack>
      ),
    },
    {
      key: "auc", header: "AUC (95% CI)", width: pixel(140), sortable: true,
      renderCell: (e) => <Figure value={e.auc?.toFixed(3) ?? "–"} sub={e.aucCi?.map((v) => v.toFixed(3)).join("–")} />,
    },
    {
      key: "sensitivity", header: "Sensitivity", width: pixel(124), sortable: true,
      renderCell: (e) => <Figure value={e.at ? pct(e.at.sensitivity, 1) : "–"} sub={ci(e.at?.sensitivity_ci)} />,
    },
    {
      key: "specificity", header: "Specificity", width: pixel(124), sortable: true,
      renderCell: (e) => <Figure value={e.at ? pct(e.at.specificity, 1) : "–"} sub={ci(e.at?.specificity_ci)} />,
    },
    {
      key: "spec90", header: "Spec @ 90% sens", width: pixel(140), sortable: true,
      renderCell: (e) => <Figure value={e.spec90 != null ? pct(e.spec90, 1) : "–"} />,
    },
    {
      key: "who", header: "WHO minimal", width: pixel(124), sortable: true,
      renderCell: (e) => (e.at ? <Verdict ok={e.at.meets_who_minimal} yes="Meets" no="Below" /> : <Text type="body">–</Text>),
    },
  ];
  // the engine rule is the decision the engine makes, so it stays as the last row whatever the sort
  return (
    <Table<EngineRow> data={rule ? [...sortedData, rule] : sortedData} columns={columns} idKey="id"
      density="balanced" dividers="rows" verticalAlign="top" plugins={{ sortable }} />
  );
}

// ============= TB HEAD CANDIDATES =============

type SetRow = Record<string, unknown> & { id: string; set: string; auc?: number; std?: Json; high?: Json; isWeak: boolean };

function pair(t?: Json): string {
  return t ? `${pct(t.sensitivity, 1)} / ${pct(t.specificity, 1)}` : "–";
}

const HEAD_COLUMNS: TableColumn<SetRow>[] = [
  { key: "set", header: "Test set", width: proportional(1.4), renderCell: (r) => <Text type="body" color="secondary">{r.set}</Text> },
  {
    key: "auc", header: "AUC", width: proportional(1),
    renderCell: (r) => r.isWeak ? (
      <HStack gap={1} vAlign="center" wrap="wrap">
        <StatusDot variant="error" label="Fails the external-site check" />
        <Text type="body" weight="semibold" hasTabularNumbers>{r.auc?.toFixed(3)}</Text>
        <Text type="supporting">fails external check</Text>
      </HStack>
    ) : <Text type="body" hasTabularNumbers>{r.auc?.toFixed(3) ?? "–"}</Text>,
  },
  { key: "std", header: "Sens / spec (standard)", width: proportional(1.2), renderCell: (r) => <Text type="body" hasTabularNumbers>{pair(r.std)}</Text> },
  { key: "high", header: "Sens / spec (high-sens)", width: proportional(1.2), renderCell: (r) => <Text type="body" hasTabularNumbers>{pair(r.high)}</Text> },
];

function HeadCard({ e }: { e: Json }) {
  const ext = e.external as Json | undefined;
  const weak = ext?.auc != null && ext.auc < 0.85;
  const rows: SetRow[] = [
    { id: "test", set: `Held-out test (n=${e.n})`, auc: e.auc, std: e.at_threshold, high: e.high_sensitivity, isWeak: false },
    ...(ext ? [{ id: "external", set: `New hospital (n=${ext.n})`, auc: ext.auc, std: ext.at_threshold, high: e.external_high_sensitivity, isWeak: weak }] : []),
  ];
  return (
    <Card padding={5}>
      <VStack gap={3}>
        <HStack gap={2} vAlign="end" wrap="wrap">
          <StackItem size="fill"><Heading level={3}>{e.label}</Heading></StackItem>
          <Text type="supporting" color="secondary">{e.version}</Text>
        </HStack>
        <Table<SetRow> data={rows} columns={HEAD_COLUMNS} idKey="id" density="compact" dividers="rows" />
        <Text type="supporting" color="secondary">
          High-sensitivity point {e.high_sensitivity_prespecified ? "pre-specified" : "chosen after this head's standard-point results were seen (post-hoc)"}.
          {e.calibration ? ` Brier ${e.calibration.brier.toFixed(3)}, ECE ${e.calibration.ece.toFixed(3)}.` : ""}
          {weak ? " Fails the external-site check: it may rely on scanner or site differences." : ""}
        </Text>
      </VStack>
    </Card>
  );
}

// ============= PAGE =============

function Loading() {
  return (
    <VStack gap={6}>
      <Grid columns={{ minWidth: 200, max: 5 }} gap={3}>
        {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} height={160} index={i} />)}
      </Grid>
      <Skeleton height={420} />
    </VStack>
  );
}

/** Engine labels as written in accuracy.json, with a known mislabel corrected (MedGemma 1.5 is not MedGemma 2). */
const plainLabel = (label: string) => label.replace("MedGemma 2 (1.5-4b-q4)", "MedGemma 1.5 4B (q4)");

export default function Accuracy() {
  return <TeamOnlyPage><AccuracyPage /></TeamOnlyPage>;
}

function AccuracyPage() {
  const [d, setD] = useState<Json | null>(null);
  const [err, setErr] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  useEffect(() => {
    api.accuracy().then(setD).catch((e) => setErr(e.message));
  }, []);

  const view = useMemo(() => {
    if (!d) return null;
    const all = Object.entries((d.engines ?? {}) as Record<string, Eng>);
    // module benchmarks carry a `benchmark` key and are shown in their own section, not in the TB table
    const engines = all.filter(([k, e]) => k !== "pipeline_rule" && !e.benchmark);
    const rule = (d.engines?.pipeline_rule as Eng | undefined) ?? undefined;
    const color = new Map(engines.filter(([, e]) => e.roc?.length).map(([k], i) => [k, ROC_COLORS[i % ROC_COLORS.length]]));
    const rows: EngineRow[] = engines.map(([k, e]) => ({
      id: k, label: plainLabel(e.label), color: color.get(k), n: e.n, isRule: false,
      detail: `n=${e.n} · threshold ${e.at_threshold?.threshold.toFixed(2) ?? "–"}`,
      auc: e.auc, aucCi: e.auc_ci, at: e.at_threshold, spec90: e.spec_at_90_sens,
    }));
    const ruleRow: EngineRow | null = rule?.at_threshold
      ? { id: "pipeline_rule", label: rule.label, n: rule.n, isRule: true, detail: `n=${rule.n} · binary rule`, at: rule.at_threshold }
      : null;
    const curves: Curve[] = engines.filter(([, e]) => e.roc?.length).map(([k, e]) => ({
      key: k, label: plainLabel(e.label), color: color.get(k)!, roc: e.roc!,
      point: e.at_threshold ? [1 - e.at_threshold.specificity, e.at_threshold.sensitivity] : undefined,
    }));
    const heads = engines.filter(([k]) => k.startsWith("tb_head_")).map(([, e]) => e as Json);
    const benchmarks = Object.values((d.benchmarks ?? {}) as Record<string, Bench>)
      .sort((a, b) => MODULE_ORDER.indexOf(a.module) - MODULE_ORDER.indexOf(b.module));
    const who = { ...WHO_FALLBACK, ...(d.who_triage_target ?? {}) } as typeof WHO_FALLBACK;
    return { rows, ruleRow, rule, curves, heads, benchmarks, who };
  }, [d]);

  const ts = d?.test_set as Json | undefined;

  return (
    <Layout
      height="fill"
      contentWidth={1440}
      header={
        <LayoutHeader hasDivider>
          <VStack gap={1}>
            <Heading level={1}>Accuracy</Heading>
            <Text type="supporting" color="secondary">
              Each module on data it was not trained or tuned on, against its target. Research testing only.
            </Text>
          </VStack>
        </LayoutHeader>
      }
      content={
        <LayoutContent role="main" padding={6}>
          <VStack gap={10}>
            {err ? (
              <Banner status="error" title="Could not load the accuracy results" description={`${err}. Reload the page to try again.`} />
            ) : !d || !view ? <Loading /> : (
              <VStack gap={10}>
                <VStack gap={4}>
                  <SectionHeading title="Scorecard" hint="The headline result of each module on its held-out or external test set." />
                  <Scorecard rule={view.rule} who={view.who} benchmarks={view.benchmarks} />
                </VStack>

                <VStack gap={4}>
                  <SectionHeading
                    title="TB on chest X-ray"
                    hint={`Every engine scored on the same ${ts?.n} held-out chest X-rays (${ts?.tb} with TB) that no CarePlix component was trained or tuned on. Source: ${ts?.source}.`}
                  />
                  <EnginesTable rows={view.rows} rule={view.ruleRow} />
                  <Text type="supporting" color="secondary">
                    WHO target product profile for a TB triage test: minimal sensitivity ≥{pct(view.who.minimal.sensitivity)} with
                    specificity ≥{pct(view.who.minimal.specificity)}; optimal ≥{pct(view.who.optimal.sensitivity)} / ≥{pct(view.who.optimal.specificity)}.
                    Confidence intervals: bootstrap (AUC) and Wilson (sensitivity, specificity).
                  </Text>
                  <Grid columns={{ minWidth: 360, max: 2 }} gap={4} align="start">
                    <Card padding={5}>
                      <VStack gap={3}>
                        <Heading level={3}>ROC curves</Heading>
                        <RocChart curves={view.curves} target={view.who.minimal} selected={selected} onSelect={setSelected}
                          rule={view.ruleRow?.at ? { label: view.ruleRow.label, point: [1 - view.ruleRow.at.specificity, view.ruleRow.at.sensitivity] } : undefined} />
                      </VStack>
                    </Card>
                    <Card padding={5}>
                      <VStack gap={3}>
                        <Heading level={3}>Targets and test set</Heading>
                        <MetadataList columns="single" label={{ position: "start", width: 160 }}>
                          <MetadataListItem label="WHO minimal">
                            <Text type="body">Sensitivity ≥{pct(view.who.minimal.sensitivity)}, specificity ≥{pct(view.who.minimal.specificity)}</Text>
                          </MetadataListItem>
                          <MetadataListItem label="WHO optimal">
                            <Text type="body">Sensitivity ≥{pct(view.who.optimal.sensitivity)}, specificity ≥{pct(view.who.optimal.specificity)}</Text>
                          </MetadataListItem>
                          <MetadataListItem label="Test set">
                            <Text type="body">{ts?.n} chest X-rays, {ts?.tb} with TB</Text>
                          </MetadataListItem>
                          {ts?.sites && (
                            <MetadataListItem label="Sites">
                              <Text type="body">
                                {Object.entries(ts.sites as Record<string, number>).map(([k, v]) => `${k[0].toUpperCase()}${k.slice(1)} ${v}`).join(", ")}
                              </Text>
                            </MetadataListItem>
                          )}
                          {d.split && (
                            <MetadataListItem label="Split">
                              <Text type="body">{d.split.dev} development, {d.split.test} test (seed {d.split.seed})</Text>
                            </MetadataListItem>
                          )}
                          <MetadataListItem label="Source"><Text type="body">{ts?.source}</Text></MetadataListItem>
                          <MetadataListItem label="Generated">
                            <Timestamp value={d.generated_at} format="date_time" type="body" color="primary" />
                          </MetadataListItem>
                        </MetadataList>
                      </VStack>
                    </Card>
                  </Grid>
                </VStack>

                {view.heads.length > 0 && (
                  <VStack gap={4}>
                    <SectionHeading
                      title="TB head candidates at both operating points"
                      hint="Standard = threshold for ≥90% sensitivity on development data. High-sensitivity = ≥95% on development data, the point the engine uses for triage (declared before MedSigLIP results existed; post-hoc for heads already evaluated). External = trained on Shenzhen only, tested on Montgomery (a different country and scanner)."
                    />
                    <Grid columns={{ minWidth: 440, max: 3 }} gap={4}>
                      {view.heads.map((e) => <HeadCard key={e.version ?? e.label} e={e} />)}
                    </Grid>
                  </VStack>
                )}

                {view.benchmarks.length > 0 && (
                  <VStack gap={4}>
                    <SectionHeading
                      title="Modules beyond TB, against Qure.ai where published"
                      hint="Each module scored on a public benchmark held out from its training; each card's caveats say how far that holds. Qure.ai figures are as they published them; where Qure published none, we say so. Research testing only."
                    />
                    <ModuleBenchmarks benchmarks={d.benchmarks} />
                  </VStack>
                )}
              </VStack>
            )}
            <ReaderAgreement />
          </VStack>
        </LayoutContent>
      }
    />
  );
}
