"use client";

/**
 * Screenings (Astryx `table`): everyone screened, what was suggested and whether the X-ray happened.
 * Frame: header with the title and the one action | headline counts | a sortable table, one row per person.
 * At 640 px and below the table keeps two columns (person with the reasons, decision) so it fits a phone.
 */
import { useEffect, useMemo, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Grid } from "@astryxdesign/core/Grid";
import { Icon } from "@astryxdesign/core/Icon";
import { HStack, Layout, LayoutContent, LayoutHeader, StackItem, VStack } from "@astryxdesign/core/Layout";
import { Link } from "@astryxdesign/core/Link";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Table, pixel, proportional, useTableSortable, useTableSortableState, type TableColumn } from "@astryxdesign/core/Table";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { Token } from "@astryxdesign/core/Token";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { Smartphone, Users } from "lucide-react";
import { api, type Screening } from "@/lib/api";

type Stage = "symptoms" | "coughs" | "read";

type Row = {
  id: string;
  person: string;
  who: string;
  xray: boolean;
  reasons: string;
  site: string;
  stage: Stage;
  created: string;
};

const STAGE: Record<Stage, { label: string; color: "green" | "gray"; rank: number }> = {
  symptoms: { label: "Symptoms", color: "gray", rank: 0 },
  coughs: { label: "Coughs", color: "gray", rank: 1 },
  read: { label: "X-ray read", color: "green", rank: 2 },
};

function row(s: Screening): Row {
  const sex = s.intake.sex ? s.intake.sex[0].toUpperCase() : "";
  return {
    id: s.id,
    person: s.person_ref || "Unnamed reference",
    who: `${s.intake.age ?? "?"} ${sex}`.trim(),
    xray: s.result?.decision === "xray",
    reasons: (s.result?.reasons || []).join(" · "),
    site: s.site || "–",
    stage: s.study_id ? "read" : s.cough ? "coughs" : "symptoms",
    created: s.created_at,
  };
}

const comparators = {
  xray: (a: Row, b: Row) => Number(b.xray) - Number(a.xray),
  stage: (a: Row, b: Row) => STAGE[a.stage].rank - STAGE[b.stage].rank,
  created: (a: Row, b: Row) => a.created.localeCompare(b.created),
};

function Decision({ r }: { r: Row }) {
  return (
    <HStack gap={2} vAlign="center">
      <StatusDot variant={r.xray ? "accent" : "success"} label={r.xray ? "X-ray suggested" : "No X-ray suggested"} />
      <Text>{r.xray ? "X-ray" : "No X-ray"}</Text>
    </HStack>
  );
}

export default function Screenings() {
  const [screenings, setScreenings] = useState<Screening[] | null>(null);
  const [err, setErr] = useState("");
  const isNarrow = useMediaQuery("(max-width: 640px)", true);
  useEffect(() => {
    api.screenings().then(setScreenings).catch((e) => setErr(e.message));
  }, []);

  const rows = useMemo(() => (screenings || []).map(row), [screenings]);
  const { sortedData, sortConfig } = useTableSortableState<Row>({
    data: rows,
    defaultSort: [{ sortKey: "created", direction: "descending" }],
    comparators,
  });
  const sortable = useTableSortable<Row>(sortConfig);

  const loaded = screenings !== null;
  const xray = rows.filter((r) => r.xray);
  const stats: [string, string | number][] = [
    ["People screened", rows.length],
    ["X-ray suggested", xray.length],
    ["X-ray done", `${xray.filter((r) => r.stage === "read").length} of ${xray.length}`],
    ["Coughs recorded", (screenings || []).filter((s) => s.cough).length],
  ];

  const person: TableColumn<Row> = {
    key: "person",
    header: "Person",
    width: proportional(1, { minWidth: 160 }),
    sortable: true,
    renderCell: (r) => (
      <VStack gap={0}>
        <Link href={`/screenings/${r.id}`} weight="medium" maxLines={1}>{r.person}</Link>
        <Text type="supporting" color="secondary" maxLines={1}>
          {isNarrow && r.reasons ? `${r.who} · ${r.reasons}` : r.who}
        </Text>
      </VStack>
    ),
  };
  const decision: TableColumn<Row> = {
    key: "xray", header: "Decision", width: pixel(isNarrow ? 104 : 128), sortable: true,
    renderCell: (r) => <Decision r={r} />,
  };
  const columns: TableColumn<Row>[] = isNarrow ? [person, decision] : [
    person,
    decision,
    {
      key: "reasons", header: "Why", width: proportional(2, { minWidth: 200 }),
      renderCell: (r) => <Text color="secondary" maxLines={1}>{r.reasons || "–"}</Text>,
    },
    { key: "site", header: "Site", width: pixel(140), sortable: true, renderCell: (r) => <Text maxLines={1}>{r.site}</Text> },
    {
      key: "stage", header: "Reached", width: pixel(128), sortable: true,
      renderCell: (r) => <Token size="sm" color={STAGE[r.stage].color} label={STAGE[r.stage].label} />,
    },
    {
      key: "created", header: "Screened", width: pixel(120), sortable: true,
      renderCell: (r) => <Timestamp value={r.created} format="relative_short" />,
    },
  ];

  return (
    <Layout
      height="fill"
      header={
        <LayoutHeader hasDivider padding={4}>
          <HStack gap={3} vAlign="center" wrap="wrap">
            <StackItem size="fill">
              <VStack gap={0}>
                <Text type="supporting" color="accent" weight="semibold">Programme</Text>
                <Heading level={1}>Screenings</Heading>
                <Text color="secondary">Everyone screened, what was suggested, and whether the X-ray happened.</Text>
              </VStack>
            </StackItem>
            <Button label="Screen a person" variant="primary" size="lg" href="/screen" icon={<Icon icon={Smartphone} />} />
          </HStack>
        </LayoutHeader>
      }
      content={
        <LayoutContent role="main" padding={0}>
          <VStack gap={0}>
            <VStack gap={4} padding={4}>
              {err && <Banner status="error" title="Could not load the screenings" description={`${err}. Reload the page to try again.`} />}
              <Grid columns={{ minWidth: 150, max: 4 }} gap={3}>
                {stats.map(([label, value]) => (
                  <Card key={label} padding={4}>
                    <VStack gap={1}>
                      <Text type="supporting" color="secondary">{label}</Text>
                      {loaded ? <Text type="display-3" hasTabularNumbers>{value}</Text> : <Skeleton height={32} width={64} />}
                    </VStack>
                  </Card>
                ))}
              </Grid>
            </VStack>
            {loaded ? (
              // the cells' own inset plus this one put the first column on the counts' content line
              <VStack paddingInline={2}>
                <Table<Row>
                  data={sortedData}
                  columns={columns}
                  idKey="id"
                  density="balanced"
                  dividers="rows"
                  textOverflow="truncate"
                  hasHover
                  plugins={{ sortable }}
                  emptyState={
                    <EmptyState title="No one screened yet" description="Screenings appear here as soon as they are saved."
                      icon={<Icon icon={Users} />} isCompact
                      actions={<Button label="Screen a person" variant="secondary" href="/screen" />} />
                  }
                />
              </VStack>
            ) : !err && (
              <VStack gap={2} padding={4}>
                {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} height={48} index={i} />)}
              </VStack>
            )}
          </VStack>
        </LayoutContent>
      }
    />
  );
}
