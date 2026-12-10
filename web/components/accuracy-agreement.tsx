"use client";

/**
 * Reader agreement in use (Astryx `table`): how often radiologists agreed with the AI's outputs while reading, one
 * row per exam with its agreement bar, then the outputs readers disagreed with most. Read from /api/feedback, the
 * agree / disagree verdicts readers give on the study page. Agreement in everyday use, not a validated accuracy figure.
 */
import { useEffect, useMemo, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Card } from "@astryxdesign/core/Card";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { Table, pixel, proportional, type TableColumn } from "@astryxdesign/core/Table";
import { Heading, Text } from "@astryxdesign/core/Text";
import { MODULE_ORDER } from "@/components/accuracy-modules";
import { MODULES, api, pct, type FeedbackSummary } from "@/lib/api";

type ModuleRow = Record<string, unknown> & {
  id: string; name: string; agree: number; disagree: number; verdicts: number; studies: number; readers: number;
};

type ItemRow = Record<string, unknown> & { id: string; output: string; exam: string; agree: number; disagree: number };

const TOP_DISAGREED = 5;

const examName = (module: string) => MODULES[module] ?? module;
const outputName = (item: string) => (item === "priority" ? "Suggested priority" : item);
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
/** agree / (agree + disagree), or "–" before any verdict */
const agreement = (agree: number, disagree: number) => (agree + disagree ? pct(agree / (agree + disagree)) : "–");
const byOrder = (module: string) => {
  const i = MODULE_ORDER.indexOf(module);
  return i < 0 ? MODULE_ORDER.length : i;
};

function Figure({ value, sub }: { value: string; sub?: string }) {
  return (
    <VStack gap={0}>
      <Text type="body" hasTabularNumbers>{value}</Text>
      {sub && <Text type="supporting" color="secondary" hasTabularNumbers>{sub}</Text>}
    </VStack>
  );
}

const MODULE_COLUMNS: TableColumn<ModuleRow>[] = [
  { key: "name", header: "Exam", width: proportional(1), renderCell: (r) => <Text type="body" weight="medium">{r.name}</Text> },
  {
    key: "agreement", header: "Agreement", width: proportional(2),
    renderCell: (r) => (
      <HStack gap={3} vAlign="center">
        <StackItem size="fill">
          <ProgressBar label={`Agreement with the AI on ${r.name}`} isLabelHidden value={r.agree} max={r.verdicts || 1} />
        </StackItem>
        <Text type="body" weight="semibold" hasTabularNumbers>{agreement(r.agree, r.disagree)}</Text>
      </HStack>
    ),
  },
  {
    key: "verdicts", header: "Verdicts", width: pixel(168),
    renderCell: (r) => <Figure value={String(r.verdicts)} sub={`${r.agree} agree · ${r.disagree} disagree`} />,
  },
  { key: "studies", header: "Studies", width: pixel(104), renderCell: (r) => <Text type="body" hasTabularNumbers>{r.studies}</Text> },
  { key: "readers", header: "Readers", width: pixel(104), renderCell: (r) => <Text type="body" hasTabularNumbers>{r.readers}</Text> },
];

const ITEM_COLUMNS: TableColumn<ItemRow>[] = [
  {
    key: "output", header: "AI output", width: proportional(2),
    renderCell: (r) => (
      <VStack gap={0}>
        <Text type="body" weight="medium">{r.output}</Text>
        <Text type="supporting" color="secondary">{r.exam}</Text>
      </VStack>
    ),
  },
  {
    key: "disagree", header: "Disagreed", width: pixel(168),
    renderCell: (r) => <Figure value={String(r.disagree)} sub={`of ${plural(r.agree + r.disagree, "verdict")}`} />,
  },
  {
    key: "agreement", header: "Agreement", width: pixel(124),
    renderCell: (r) => <Text type="body" hasTabularNumbers>{agreement(r.agree, r.disagree)}</Text>,
  },
];

export function ReaderAgreement() {
  const [d, setD] = useState<FeedbackSummary | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    api.feedbackSummary().then(setD).catch((e) => setErr(e.message));
  }, []);

  const view = useMemo(() => {
    if (!d) return null;
    const modules: ModuleRow[] = Object.entries(d.modules ?? {})
      .map(([k, m]) => ({ id: k, name: examName(k), ...m, verdicts: m.agree + m.disagree }))
      .filter((r) => r.verdicts > 0)
      .sort((a, b) => byOrder(a.id) - byOrder(b.id) || b.verdicts - a.verdicts);
    const disagreed: ItemRow[] = (d.items ?? [])
      .filter((i) => i.disagree > 0)
      .sort((a, b) => b.disagree - a.disagree || a.agree - b.agree || a.item.localeCompare(b.item))
      .slice(0, TOP_DISAGREED)
      .map((i) => ({ id: `${i.module}:${i.item}`, output: outputName(i.item), exam: examName(i.module), agree: i.agree, disagree: i.disagree }));
    return { modules, disagreed };
  }, [d]);

  return (
    <VStack gap={4}>
      <VStack gap={1}>
        <Heading level={2}>Reader agreement in use</Heading>
        <Text type="body" color="secondary">
          How often radiologists agreed with the AI&apos;s outputs while reading studies, by exam.
        </Text>
      </VStack>
      {err ? (
        <Banner status="error" title="Could not load reader agreement" description={`${err}. Reload the page to try again.`} />
      ) : !view ? (
        <Skeleton height={160} />
      ) : !view.modules.length ? (
        <Card padding={5}>
          <EmptyState title="No verdicts yet"
            description="Radiologists agree or disagree with each AI output on the study page; agreement shows here." />
        </Card>
      ) : (
        <>
          <Table<ModuleRow> data={view.modules} columns={MODULE_COLUMNS} idKey="id" density="balanced" dividers="rows"
            verticalAlign="middle" />
          <Text type="supporting" color="secondary">
            Agreement in everyday use, not a validated accuracy measure: readers see the AI&apos;s output before they
            give a verdict, and only the outputs they chose to rate are counted.
          </Text>
          <VStack gap={3}>
            <Heading level={3}>Outputs readers disagreed with most</Heading>
            {view.disagreed.length ? (
              <Table<ItemRow> data={view.disagreed} columns={ITEM_COLUMNS} idKey="id" density="compact" dividers="rows"
                verticalAlign="top" />
            ) : (
              <Text type="body" color="secondary">Readers have not disagreed with any AI output yet.</Text>
            )}
          </VStack>
        </>
      )}
    </VStack>
  );
}
