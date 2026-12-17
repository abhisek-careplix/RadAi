"use client";

/**
 * Model registry (Astryx `table`): every task's models with status, licence gate and performance gate as sortable
 * rows grouped by task, and every model and dataset licence on a second tab. The engine uses a model clinically only
 * when it passes both gates; everything else runs in shadow.
 */
import { useEffect, useMemo, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { HStack, Layout, LayoutContent, LayoutHeader, StackItem, VStack } from "@astryxdesign/core/Layout";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Heading, Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { LicencesTable, ModelsTable, taskLabel, type LicenceRow, type ModelRow } from "@/components/registry-tables";
import { TeamOnlyPage } from "@/components/ui";
import { type Json, api } from "@/lib/api";
import { SCREENING } from "@/lib/features";

/** Phase 2 entries (cough screening) stay out of the registry while screening is parked. */
const shown = (e?: Json) => SCREENING || e?.phase !== 2;

type View = "models" | "licences";

function Service({ ok, label, warnOnly = false }: { ok: boolean; label: string; warnOnly?: boolean }) {
  return (
    <HStack gap={1} vAlign="center">
      <StatusDot variant={ok ? "success" : warnOnly ? "warning" : "error"} label={label} />
      <Text type="supporting">{label}</Text>
    </HStack>
  );
}

const sentence = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);

export default function Registry() {
  return <TeamOnlyPage><RegistryPage /></TeamOnlyPage>;
}

function RegistryPage() {
  const [reg, setReg] = useState<Json | null>(null);
  const [status, setStatus] = useState<Json | null>(null);
  const [err, setErr] = useState("");
  const [view, setView] = useState<View>("models");
  const [query, setQuery] = useState("");
  const [state, setState] = useState("all");
  useEffect(() => {
    api.registry().then(setReg).catch((e) => setErr(e.message));
    api.status().then(setStatus).catch(() => {});
  }, []);
  const svc = status?.services || {};

  const data = useMemo(() => {
    if (!reg) return null;
    const avail: string[] = status?.available_models || [];
    const tasks = Object.entries((reg.tasks ?? {}) as Record<string, Json[]>)
      .filter(([task]) => shown(reg.task_definitions?.[task]));
    const models: ModelRow[] = tasks.flatMap(([task, rows]) => rows.map((a) => ({
      id: `${task}:${a.model}`, task, group: taskLabel(task), model: a.model, name: a.name, tier: a.tier,
      status: a.status, isAvailable: avail.includes(a.model),
      licence: a.licence_gate, performance: a.performance_gate,
      metrics: Object.entries((a.metrics || {}) as Record<string, number>),
    })));
    const licences: LicenceRow[] = [
      ...Object.entries((reg.models ?? {}) as Record<string, Json>).filter(([, m]) => shown(m)).map(([k, m]): LicenceRow => ({
        id: `model:${k}`, kind: "Model", name: m.name, detail: `${m.tier}${m.integrated === false ? " · not integrated" : ""}`,
        licence: m.licence?.weights || m.licence?.code || "–",
        commercial: sentence(String(m.licence?.commercial || "–").replace(/_/g, " ")), isVerified: !!m.licence?.verified,
      })),
      ...Object.entries((reg.datasets ?? {}) as Record<string, Json>).filter(([, d]) => shown(d)).map(([k, d]): LicenceRow => ({
        id: `dataset:${k}`, kind: "Dataset", name: d.name, detail: "dataset", licence: d.licence || "none stated",
        commercial: sentence(String(d.commercial).replace(/_/g, " ")), isVerified: !!d.verified,
      })),
    ];
    return { models, licences, groupOrder: tasks.map(([t]) => taskLabel(t)) };
  }, [reg, status]);

  const q = query.trim().toLowerCase();
  const models = (data?.models ?? []).filter((r) =>
    (state === "all" || r.status === state) && (!q || `${r.name} ${r.model} ${r.group} ${r.task}`.toLowerCase().includes(q)));
  const licences = (data?.licences ?? []).filter((r) =>
    !q || `${r.name} ${r.licence} ${r.commercial} ${r.kind}`.toLowerCase().includes(q));
  const production = (data?.models ?? []).filter((r) => r.status === "production").length;

  return (
    <Layout
      height="fill"
      header={
        <LayoutHeader hasDivider>
          <VStack gap={2}>
            <Heading level={1}>Model registry</Heading>
            <TabList value={view} onChange={(v) => setView(v as View)} isFullBleed>
              <Tab value="models" label={`Models by task${data ? ` (${data.models.length})` : ""}`} />
              <Tab value="licences" label={`Licences${data ? ` (${data.licences.length})` : ""}`} />
            </TabList>
          </VStack>
        </LayoutHeader>
      }
      content={
        <LayoutContent role="main" padding={0}>
          <VStack gap={0}>
            <VStack gap={3} padding={4} paddingBlockEnd={0}>
              <Text type="body" color="secondary">
                {reg?.mode === "clinical"
                  ? "Clinical mode: for each task the engine uses the best model that has passed both the licence gate and the performance gate. Everything else runs in shadow, logged for evaluation and never used."
                  : "Research mode: for each task the engine uses the best model that has passed the performance gate, even before its licence is signed off. Models that have not passed are labelled research only: they can raise the priority internally, and a customer never sees them. Everything else runs in shadow, logged for evaluation."}
                {" "}Combining models is not assumed to help.
              </Text>
              {reg && (
                <HStack gap={4} vAlign="center" wrap="wrap">
                  <Token size="sm" color="blue" label={`Engine ${reg.engine_version}`} />
                  <Service ok={reg.mode === "clinical"} label={`${sentence(String(reg.mode))} mode`} warnOnly />
                  <Token size="sm" color="gray" label={`Registry ${reg.registry_digest}`} />
                  {svc.orthanc && <Service ok={svc.orthanc.ok} label={`PACS ${svc.orthanc.ok ? "connected" : "offline"}`} />}
                  {svc.medgemma && <Service ok={svc.medgemma.ok} label={`MedGemma ${svc.medgemma.ok ? "serving" : "offline"}`} />}
                  {svc.gemini && <Service ok={svc.gemini.ok} label={`Gemini ${svc.gemini.ok ? "configured" : "needs key / Vertex"}`} warnOnly />}
                </HStack>
              )}
            </VStack>
            <HStack gap={3} vAlign="center" wrap="wrap" padding={4}>
              <StackItem size="fill">
                <TextInput label={view === "models" ? "Search models" : "Search licences"} isLabelHidden type="search"
                  startIcon="search" hasClear value={query} onChange={setQuery}
                  placeholder={view === "models" ? "Search by model or task" : "Search by model, dataset or licence"} />
              </StackItem>
              {view === "models" && (
                <SegmentedControl label="Filter by status" value={state} onChange={setState} size="sm">
                  <SegmentedControlItem label="All" value="all" />
                  <SegmentedControlItem label={`Production${data ? ` (${production})` : ""}`} value="production" />
                  <SegmentedControlItem label="Shadow" value="shadow" />
                </SegmentedControl>
              )}
            </HStack>
            {err && (
              <VStack padding={4}>
                <Banner status="error" title="Could not load the model registry" description={`${err}. Reload the page to try again.`} />
              </VStack>
            )}
            {!data ? (
              !err && (
                <VStack gap={2} padding={4}>
                  {[0, 1, 2, 3, 4, 5].map((i) => <Skeleton key={i} height={64} index={i} />)}
                </VStack>
              )
            ) : view === "models" ? (
              <ModelsTable rows={models} groupOrder={data.groupOrder} defs={reg?.task_definitions ?? {}} models={reg?.models} />
            ) : (
              <LicencesTable rows={licences} models={reg?.models} />
            )}
          </VStack>
        </LayoutContent>
      }
    />
  );
}
