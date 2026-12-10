"use client";

/**
 * The model registry as rows (Astryx `table`, sortable, with `table-grouped` sections): every task's models with
 * their status and both gates, and every model and dataset licence. A gate that blocks shows its reasons in the row.
 * Tasks and models the registry marks as Phase 2 (cough screening) are hidden unless community screening is on.
 */
import { useEffect, useMemo, useState } from "react";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { HStack, VStack } from "@astryxdesign/core/Layout";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import {
  Table,
  pixel,
  proportional,
  useTableGroupedRows,
  useTableSortable,
  useTableSortableState,
  type TableColumn,
} from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { type Json, api } from "@/lib/api";
import { SCREENING } from "@/lib/features";

export const TASK_LABEL: Record<string, string> = {
  tb_screen: "Tuberculosis (chest X-ray)", quality: "Image quality", findings: "Other findings", localize: "Localisation",
  report: "Report drafting", second_opinion: "Independent second read",
};

export const taskLabel = (task: string) => TASK_LABEL[task] || task;

/** "Gate: test auc ≥ 0.9 · …", or the advisory note for tasks with no validated test set. */
export function gateText(def?: Json): string {
  return def?.gate?.kind === "metrics"
    ? `Gate: ${Object.entries(def.gate.min as Record<string, number>).map(([k, v]) => `${k.replace(/_/g, " ")} ≥ ${v}`).join(" · ")}`
    : "Gate: no validated test set yet (advisory only)";
}

// ============= PHASE 2 =============

/** A registry entry (task definition or model) parked with community screening for Phase 2. */
const isPhase2 = (entry?: Json) => entry?.phase === 2;

const NO_MODELS: Record<string, Json> = {};
let registryRequest: Promise<Json> | null = null;

/**
 * Ids of the models the registry marks as Phase 2, or null until known. Read from `models` (the registry's
 * `models` map) when the page passes it, otherwise from one shared read of the registry. Empty when screening is on.
 */
function useParkedModels(models?: Record<string, Json>): Set<string> | null {
  const [fetched, setFetched] = useState<Record<string, Json> | null>(null);
  useEffect(() => {
    if (SCREENING || models) return;
    let isCurrent = true;
    registryRequest ??= api.registry();
    registryRequest
      .then((reg) => { if (isCurrent) setFetched((reg.models ?? {}) as Record<string, Json>); })
      .catch(() => { registryRequest = null; });
    return () => { isCurrent = false; };
  }, [models]);
  const source = SCREENING ? NO_MODELS : models ?? fetched;
  return useMemo(
    () => (source ? new Set(Object.entries(source).filter(([, m]) => isPhase2(m)).map(([id]) => id)) : null),
    [source],
  );
}

function ParkedNote() {
  if (SCREENING) return null;
  return (
    <VStack padding={4}>
      <Text type="supporting" color="secondary">Cough screening models are parked for Phase 2 and hidden here.</Text>
    </VStack>
  );
}

// ============= TABLES =============

export type ModelRow = Record<string, unknown> & {
  id: string; task: string; group: string; model: string; name: string; tier: string;
  status: "production" | "shadow"; isAvailable: boolean;
  licence: { passed: boolean; reasons: string[] }; performance: { passed: boolean; reasons: string[] };
  metrics: [string, number][];
};

export type LicenceRow = Record<string, unknown> & {
  id: string; kind: "Model" | "Dataset"; name: string; detail: string; licence: string; commercial: string; isVerified: boolean;
};

function Status({ variant, label }: { variant: "success" | "warning" | "error" | "neutral"; label: string }) {
  return (
    <HStack gap={2} vAlign="center">
      <StatusDot variant={variant} label={label} />
      <Text type="body">{label}</Text>
    </HStack>
  );
}

function Gate({ gate }: { gate: { passed: boolean; reasons: string[] } }) {
  return (
    <VStack gap={1}>
      <Status variant={gate.passed ? "success" : "error"} label={gate.passed ? "Passed" : "Blocked"} />
      {!gate.passed && gate.reasons.map((r) => <Text key={r} type="supporting" color="secondary">{r}</Text>)}
    </VStack>
  );
}

const MODEL_COLUMNS: TableColumn<ModelRow>[] = [
  {
    key: "name", header: "Model", width: proportional(1.3), sortable: true,
    renderCell: (a) => (
      <VStack gap={0}>
        <Text type="body" weight="medium">{a.name}</Text>
        <Text type="supporting" color="secondary">{a.model} · {a.tier}</Text>
      </VStack>
    ),
  },
  {
    key: "status", header: "Status", width: pixel(128), sortable: true,
    renderCell: (a) => <Status variant={a.status === "production" ? "success" : "warning"} label={a.status === "production" ? "Production" : "Shadow"} />,
  },
  {
    key: "isAvailable", header: "This server", width: pixel(148), sortable: true,
    renderCell: (a) => <Status variant={a.isAvailable ? "success" : "neutral"} label={a.isAvailable ? "Available" : "Not running here"} />,
  },
  { key: "licence", header: "Licence gate", width: proportional(1.2), sortable: true, renderCell: (a) => <Gate gate={a.licence} /> },
  { key: "performance", header: "Performance gate", width: proportional(1), sortable: true, renderCell: (a) => <Gate gate={a.performance} /> },
  {
    key: "metrics", header: "Metrics", width: proportional(1),
    renderCell: (a) => a.metrics.length ? (
      <VStack gap={0}>
        {a.metrics.map(([k, v]) => (
          <HStack key={k} gap={2} hAlign="between">
            <Text type="supporting" color="secondary">{k.replace(/_/g, " ")}</Text>
            <Text type="supporting" weight="medium" hasTabularNumbers>{Number(v).toFixed(3)}</Text>
          </HStack>
        ))}
      </VStack>
    ) : <Text type="supporting" color="secondary">Not measured</Text>,
  },
];

const byGate = (g: { passed: boolean; reasons: string[] }) => (g.passed ? 0 : 1);

export function ModelsTable({ rows: allRows, groupOrder: allGroups, defs, models }: {
  rows: ModelRow[]; groupOrder: string[]; defs: Record<string, Json>;
  /** the registry's `models` map; read from the registry when not given */
  models?: Record<string, Json>;
}) {
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const parkedModels = useParkedModels(models);
  const { rows, groupOrder } = useMemo(() => {
    if (SCREENING) return { rows: allRows, groupOrder: allGroups };
    const parkedTasks = new Set(Object.keys(defs).filter((t) => isPhase2(defs[t])));
    const parkedGroups = new Set([...parkedTasks].map(taskLabel));
    return {
      rows: allRows.filter((r) => !parkedTasks.has(r.task) && !parkedModels?.has(r.model)),
      groupOrder: allGroups.filter((g) => !parkedGroups.has(g)),
    };
  }, [allRows, allGroups, defs, parkedModels]);
  const { sortedData, sortConfig } = useTableSortableState<ModelRow>({
    data: rows,
    comparators: {
      name: (a, b) => a.name.localeCompare(b.name),
      status: (a, b) => a.status.localeCompare(b.status),
      isAvailable: (a, b) => Number(b.isAvailable) - Number(a.isAvailable),
      licence: (a, b) => byGate(a.licence) - byGate(b.licence),
      performance: (a, b) => byGate(a.performance) - byGate(b.performance),
    },
  });
  const sortable = useTableSortable<ModelRow>(sortConfig);
  // sections stay in registry order; the chosen sort orders the models inside each section
  const ordered = groupOrder.flatMap((g) => sortedData.filter((r) => r.group === g));
  const grouped = useTableGroupedRows<ModelRow>({
    data: ordered,
    groupBy: (r) => r.group,
    groupOrder,
    collapsedGroups: collapsed,
    onToggleGroup: (key) => setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    }),
    getRowKey: (r) => r.id,
    renderGroupHeader: (key, count) => {
      const task = rows.find((r) => r.group === key)?.task ?? "";
      const def = defs[task];
      return (
        <VStack gap={0}>
          <HStack gap={2} vAlign="center">
            <Text type="body" weight="bold">{key}</Text>
            <Text type="supporting" color="secondary">{count} model{count === 1 ? "" : "s"}</Text>
          </HStack>
          {def?.description && <Text type="supporting" color="secondary">{def.description}</Text>}
          <Text type="supporting" color="secondary">{gateText(def)}</Text>
        </VStack>
      );
    },
  });
  return (
    <VStack gap={0}>
      <Table<ModelRow> data={grouped.data} columns={MODEL_COLUMNS} idKey={grouped.idKey} density="balanced" dividers="rows"
        verticalAlign="top" textOverflow="wrap" plugins={{ grouped: grouped.plugin, sortable }}
        emptyState={<EmptyState isCompact title="No models match" description="Clear the search or the status filter." />} />
      <ParkedNote />
    </VStack>
  );
}

const LICENCE_COLUMNS: TableColumn<LicenceRow>[] = [
  {
    key: "name", header: "Model or data", width: proportional(1.6), sortable: true,
    renderCell: (r) => (
      <VStack gap={0}>
        <Text type="body" weight="medium">{r.name}</Text>
        <Text type="supporting" color="secondary">{r.detail}</Text>
      </VStack>
    ),
  },
  { key: "licence", header: "Licence", width: proportional(1.4), sortable: true, renderCell: (r) => <Text type="body" color="secondary">{r.licence}</Text> },
  { key: "commercial", header: "Commercial use", width: pixel(200), sortable: true, renderCell: (r) => <Text type="body">{r.commercial}</Text> },
  {
    key: "isVerified", header: "Legal review", width: pixel(220), sortable: true,
    renderCell: (r) => <Status variant={r.isVerified ? "success" : "warning"} label={r.isVerified ? "Signed off" : "Awaiting legal sign-off"} />,
  },
];

export function LicencesTable({ rows: allRows, models }: {
  rows: LicenceRow[];
  /** the registry's `models` map; read from the registry when not given */
  models?: Record<string, Json>;
}) {
  const parkedModels = useParkedModels(models);
  const rows = useMemo(
    () => (parkedModels?.size ? allRows.filter((r) => !(r.kind === "Model" && parkedModels.has(r.id.replace(/^model:/, "")))) : allRows),
    [allRows, parkedModels],
  );
  const { sortedData, sortConfig } = useTableSortableState<LicenceRow>({
    data: rows,
    comparators: { isVerified: (a, b) => Number(b.isVerified) - Number(a.isVerified) },
  });
  const sortable = useTableSortable<LicenceRow>(sortConfig);
  return (
    <VStack gap={0}>
      <Table<LicenceRow> data={sortedData} columns={LICENCE_COLUMNS} idKey="id" density="balanced" dividers="rows"
        verticalAlign="top" textOverflow="wrap" plugins={{ sortable }}
        emptyState={<EmptyState isCompact title="No licences match" description="Clear the search to see every model and dataset." />} />
      <ParkedNote />
    </VStack>
  );
}
