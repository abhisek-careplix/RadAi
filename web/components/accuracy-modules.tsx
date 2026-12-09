"use client";

/**
 * One card per module benchmark (Astryx `table-collapsible` shape): each benchmark brings its own columns, so each
 * card owns its table. Every number comes straight from the benchmark's `display` rows as the evaluation wrote them.
 */
import { Card } from "@astryxdesign/core/Card";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { Table, proportional, type TableColumn } from "@astryxdesign/core/Table";
import { Heading, Text } from "@astryxdesign/core/Text";

export type Bench = {
  module: string;
  title: string;
  benchmark: string;
  dataset: { name: string; n: number; positives?: number; note?: string };
  headline: { metric: string; careplix?: string; value?: number; comparator_value?: number };
  comparator?: { name: string; published?: string };
  display: { columns: string[]; rows: string[][]; footnote?: string };
  caveats?: string[];
};

export const MODULE_ORDER = ["chest_xray", "head_ct", "chest_ct", "msk_xray"];

export function datasetLine(b: Bench): string {
  return `${b.dataset.name} · n=${b.dataset.n}${b.dataset.positives != null ? ` · ${b.dataset.positives} positive` : ""}`;
}

type Row = Record<string, unknown> & { id: string };

function ModuleCard({ b }: { b: Bench }) {
  const rows: Row[] = b.display.rows.map((r, i) => ({ id: String(i), ...Object.fromEntries(r.map((cell, j) => [`c${j}`, cell])) }));
  const columns: TableColumn<Row>[] = b.display.columns.map((c, j) => ({
    key: `c${j}`,
    header: c,
    width: proportional(j ? 1 : 2),
    renderCell: (row) => (
      <Text type="body" hasTabularNumbers={j > 0}>{String(row[`c${j}`] ?? "")}</Text>
    ),
  }));
  const h = b.headline;
  return (
    <Card padding={5} id={`module-${b.module}`}>
      <VStack gap={4}>
        <HStack gap={2} vAlign="end" wrap="wrap">
          <StackItem size="fill"><Heading level={3}>{b.title}</Heading></StackItem>
          <Text type="supporting" color="secondary">{datasetLine(b)}</Text>
        </HStack>

        {h?.value != null && (
          <HStack gap={8} wrap="wrap">
            <VStack gap={0}>
              <Text type="supporting" color="secondary">CarePlix · {h.metric}</Text>
              <Heading level={2}>{h.value.toFixed(3)}</Heading>
            </VStack>
            {h.comparator_value != null && (
              <VStack gap={0}>
                <Text type="supporting" color="secondary">{b.comparator?.name} · published</Text>
                <Heading level={2} color="secondary">{h.comparator_value.toFixed(3)}</Heading>
              </VStack>
            )}
          </HStack>
        )}

        <Table<Row> data={rows} columns={columns} idKey="id" density="compact" dividers="rows" textOverflow="wrap" />

        <VStack gap={1}>
          {b.display.footnote && <Text type="supporting" color="secondary">{b.display.footnote}</Text>}
          {b.comparator?.published && !h?.comparator_value && (
            <Text type="supporting" color="secondary">{b.comparator.name}: {b.comparator.published}</Text>
          )}
        </VStack>

        {(b.caveats?.length ?? 0) > 0 && (
          <Collapsible defaultIsOpen={false} chevronPosition="start"
            trigger={<Text type="label">Caveats ({b.caveats!.length})</Text>}>
            <List density="compact" listStyle="disc">
              {b.caveats!.map((c) => <ListItem key={c} label={<Text type="supporting" color="secondary">{c}</Text>} />)}
            </List>
          </Collapsible>
        )}
      </VStack>
    </Card>
  );
}

export function ModuleBenchmarks({ benchmarks }: { benchmarks: Record<string, Bench> }) {
  const list = Object.values(benchmarks).sort((a, b) => MODULE_ORDER.indexOf(a.module) - MODULE_ORDER.indexOf(b.module));
  return (
    <VStack gap={4}>
      {list.map((b) => <ModuleCard key={b.benchmark} b={b} />)}
    </VStack>
  );
}
