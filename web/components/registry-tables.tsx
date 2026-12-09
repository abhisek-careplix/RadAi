"use client";

/**
 * The model registry as rows (Astryx `table`, sortable, with `table-grouped` sections): every task's models with
 * their status and both gates, and every model and dataset licence. A gate that blocks shows its reasons in the row.
 */
import { useState } from "react";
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
import type { Json } from "@/lib/api";

export const TASK_LABEL: Record<string, string> = {
  tb_screen: "TB screening", quality: "Image quality", findings: "Other findings", localize: "Localisation",
  report: "Report drafting", second_opinion: "Independent second read",
};

export const taskLabel = (task: string) => TASK_LABEL[task] || task;

/** "Gate: test auc ≥ 0.9 · …", or the advisory note for tasks with no validated test set. */
export function gateText(def?: Json): string {
  return def?.gate?.kind === "metrics"
    ? `Gate: ${Object.entries(def.gate.min as Record<string, number>).map(([k, v]) => `${k.replace(/_/g, " ")} ≥ ${v}`).join(" · ")}`
    : "Gate: no validated test set yet (advisory only)";
}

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

export function ModelsTable({ rows, groupOrder, defs }: { rows: ModelRow[]; groupOrder: string[]; defs: Record<string, Json> }) {
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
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
    <Table<ModelRow> data={grouped.data} columns={MODEL_COLUMNS} idKey={grouped.idKey} density="balanced" dividers="rows"
      verticalAlign="top" textOverflow="wrap" plugins={{ grouped: grouped.plugin, sortable }}
      emptyState={<EmptyState isCompact title="No models match" description="Clear the search or the status filter." />} />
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

export function LicencesTable({ rows }: { rows: LicenceRow[] }) {
  const { sortedData, sortConfig } = useTableSortableState<LicenceRow>({
    data: rows,
    comparators: { isVerified: (a, b) => Number(b.isVerified) - Number(a.isVerified) },
  });
  const sortable = useTableSortable<LicenceRow>(sortConfig);
  return (
    <Table<LicenceRow> data={sortedData} columns={LICENCE_COLUMNS} idKey="id" density="balanced" dividers="rows"
      verticalAlign="top" textOverflow="wrap" plugins={{ sortable }}
      emptyState={<EmptyState isCompact title="No licences match" description="Clear the search to see every model and dataset." />} />
  );
}
