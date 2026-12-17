"use client";

/**
 * Worklist (Astryx `incident-console`): studies grouped by what they need from a reader, each row with its image,
 * and an inspector that previews the selected study. Frame: header | grouped rows | inspector (resizable).
 * At 1024 px and below the inspector becomes a bottom sheet.
 */
import { useCallback, useEffect, useMemo, useState, type CSSProperties } from "react";
import { useRouter } from "next/navigation";
import { AspectRatio } from "@astryxdesign/core/AspectRatio";
import { Banner } from "@astryxdesign/core/Banner";
import { BottomSheet } from "@astryxdesign/core/BottomSheet";
import { Button } from "@astryxdesign/core/Button";
import { Divider } from "@astryxdesign/core/Divider";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { HStack, Layout, LayoutContent, LayoutHeader, LayoutPanel, StackItem, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { ResizeHandle, useResizable } from "@astryxdesign/core/Resizable";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Heading, Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Thumbnail } from "@astryxdesign/core/Thumbnail";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { useToast } from "@astryxdesign/core/Toast";
import { ToggleButton } from "@astryxdesign/core/ToggleButton";
import { Token } from "@astryxdesign/core/Token";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { Archive, ListTodo, Upload } from "lucide-react";
import { ImportDialog } from "@/components/import-dialog";
import { contextLine } from "@/components/review";
import { InternalOnly } from "@/components/ui";
import { api, type Study } from "@/lib/api";
import { clean, critical, DOT, EXAM, exam, findingName, GROUPS, group, inGroup, needsSeries, reason, thumb, type Group } from "@/lib/studies";

const styles: Record<string, CSSProperties> = {
  fill: { height: "100%", minHeight: 0 },
  searchRow: { padding: "var(--spacing-3)" },
  groupHeader: { padding: "var(--spacing-2) var(--spacing-3)", backgroundColor: "var(--color-background-muted)" },
  rows: { overflowY: "auto", minHeight: 0 },
  inspector: { padding: "var(--spacing-4)", height: "100%", overflowY: "auto" },
  viewer: { backgroundColor: "var(--viewer)", borderRadius: "var(--radius-md, 8px)", overflow: "hidden" },
  image: { width: "100%", height: "100%", objectFit: "contain" },
};

function useStudies(removed: boolean) {
  const [list, setList] = useState<{ removed: boolean; studies: Study[] } | null>(null);
  const [err, setErr] = useState("");
  // a list answers for the view it was asked for: a late worklist refresh never lands in the removed view
  const load = useCallback(() => api.studies(removed)
    .then((s) => { setList({ removed, studies: s }); setErr(""); }).catch((e) => setErr(e.message)), [removed]);
  const studies = list && list.removed === removed ? list.studies : null;
  const busy = (studies || []).some((s) => s.status === "queued" || s.status === "running");
  useEffect(() => {
    load();
    const t = setInterval(load, busy ? 3000 : 15000);
    return () => clearInterval(t);
  }, [load, busy]);
  return { studies, err, load };
}

/** Who has the report: so two readers do not pick up the same study. */
function who(s: Study): string {
  if (s.report_status === "reviewed") return s.report_by ? `signed by ${s.report_by.split("@")[0]}` : "";
  return s.report_by ? `draft by ${s.report_by.split("@")[0]}` : "";
}

function Rows({ studies, selectedId, onSelect, onOpen }: {
  studies: Study[]; selectedId: string | null; onSelect: (id: string) => void; onOpen: (id: string) => void;
}) {
  const groups = GROUPS.map((g) => ({ ...g, items: inGroup(studies, g.key) })).filter((g) => g.items.length);
  if (!groups.length) {
    return <EmptyState title="No studies match" description="Clear the search or the exam filter, or import a study."
      icon={<ListTodo aria-hidden />} />;
  }
  return (
    <VStack gap={0}>
      {groups.map((g) => (
        <VStack gap={0} key={g.key}>
          <HStack gap={2} vAlign="center" style={styles.groupHeader}>
            <Text type="label" color="secondary">{g.label}</Text>
            <Text type="supporting" color="secondary">{g.items.length}</Text>
            <StackItem size="fill"><Text type="supporting" color="secondary">{g.hint}</Text></StackItem>
          </HStack>
          <List density="compact" hasDividers>
            {g.items.map((s) => (
              <ListItem
                key={s.id}
                label={s.label}
                description={(s.archived_at ? [exam(s), `Removed: ${s.archive_reason || "no reason given"}`]
                  : [exam(s), reason(s), who(s)]).filter(Boolean).join(" · ")}
                startContent={<Thumbnail src={thumb(s.id, 128)} alt={`${exam(s)} image`} label={s.label} />}
                endContent={
                  <HStack gap={3} vAlign="center">
                    {critical(s) && <Token size="sm" color="red" label="Time-critical" />}
                    <StatusDot variant={DOT[g.key]} label={g.label} isPulsing={g.key === "analysing"} />
                    <Timestamp value={s.created_at} format="relative_short" />
                  </HStack>
                }
                onClick={(e) => (e.detail === 2 ? onOpen(s.id) : onSelect(s.id))}
                isSelected={s.id === selectedId}
              />
            ))}
          </List>
        </VStack>
      ))}
    </VStack>
  );
}

function Inspector({ id, summary, onRerun }: { id: string; summary: Study; onRerun: () => void }) {
  const [detail, setDetail] = useState<Study | null>(null);
  useEffect(() => {
    let live = true;
    api.study(id).then((s) => live && setDetail(s)).catch(() => {});
    return () => { live = false; };
  }, [id, summary.status, summary.report_status]);
  const s = detail?.id === id ? detail : summary;
  const g = group(s);
  const r = s.analysis?.result;
  const flagged = (r?.findings || []).filter((f) => f.flag).slice(0, 6);
  const meas = Object.entries(r?.measurements || {}).filter(([k]) => !/volume|left|right/i.test(k)).slice(0, 4);
  const tb = r?.tb;
  return (
    <VStack gap={4} style={styles.inspector}>
      <AspectRatio ratio={1} style={styles.viewer}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={thumb(id, 640)} alt={`${exam(s)} preview`} style={styles.image} />
      </AspectRatio>

      <VStack gap={2}>
        <HStack gap={2} vAlign="center" wrap="wrap">
          <StatusDot variant={DOT[g]} label={GROUPS.find((x) => x.key === g)!.label} />
          <Text type="label">{GROUPS.find((x) => x.key === g)!.label}</Text>
          {critical(s) && <Token size="sm" color="red" label="Time-critical" />}
          <Token size="sm" label={exam(s)} />
          {s.report_status === "reviewed"
            ? <Token size="sm" color="green" label={`Signed${s.report?.reviewer ? ` by ${s.report.reviewer.split("@")[0]}` : ""}`} />
            : s.report_by ? <Token size="sm" color="blue" label={`Draft by ${s.report_by.split("@")[0]}`} />
              : <Token size="sm" color="gray" label="Not signed" />}
          {s.communicated_at && <Token size="sm" color="green" label="Result passed on" />}
        </HStack>
        <Heading level={2}>{s.label}</Heading>
        {contextLine(s.context, s.label) && <Text type="body">{contextLine(s.context, s.label)}</Text>}
        <Text type="supporting" color="secondary">{reason(s)}</Text>
      </VStack>

      <HStack gap={2} wrap="wrap">
        <Button label="Open study" variant="primary" href={`/studies/${s.id}`} />
        <Button label="Open full viewer" variant="secondary" href={s.ohif_url} />
        <Button label="Re-run AI" variant="ghost" onClick={onRerun} isDisabled={g === "analysing"} />
      </HStack>

      {needsSeries(s) && (
        <Banner status="warning" title="Upload the whole series"
          description="This CT has too few images for the AI. Import the series as a zip or all of its DICOM files." />
      )}

      {(s.triage?.reasons?.length || 0) > 0 && (
        <VStack gap={1}>
          <Heading level={3}>Why this priority</Heading>
          <List density="compact">
            {s.triage!.reasons.slice(0, 5).map((x) => <ListItem key={x} label={clean(x)} />)}
          </List>
        </VStack>
      )}

      {(tb || flagged.length > 0 || meas.length > 0) && (
        <VStack gap={1}>
          <Heading level={3}>AI findings</Heading>
          <List density="compact" hasDividers>
            {tb && (
              <ListItem label={`TB screening: ${tb.call}`} description={`score ${tb.score.toFixed(2)} · alert level ${tb.threshold.toFixed(2)}`}
                endContent={<InternalOnly><Token size="sm" color={tb.validated ? "green" : "gray"} label={tb.validated ? "Gate-cleared" : "Research only"} /></InternalOnly>} />
            )}
            {flagged.map((f, i) => (
              <ListItem key={`${f.name}-${i}`} label={findingName(f.name)}
                description={[f.diameter_mm ? `${f.diameter_mm.toFixed(0)} mm` : "", f.location || "", f.urgency || "", `score ${f.score.toFixed(2)}`].filter(Boolean).join(" · ")}
                endContent={<InternalOnly><Token size="sm" color={f.validated ? "green" : "gray"} label={f.validated ? "Gate-cleared" : "Research only"} /></InternalOnly>} />
            ))}
            {meas.map(([k, m]) => (
              <ListItem key={k} label={k} endContent={<Text type="body">{typeof m.value === "number" ? m.value.toFixed(m.value < 10 ? 1 : 0) : String(m.value)} {m.unit || ""}</Text>} />
            ))}
          </List>
        </VStack>
      )}

      <Divider />
      <MetadataList columns="single" label={{ position: "start", width: 96 }}>
        <MetadataListItem label="Exam"><Text type="body">{exam(s)} · {s.modality}</Text></MetadataListItem>
        <MetadataListItem label="Source"><Text type="body">{s.source === "pacs" ? "Received from PACS" : "Uploaded"}</Text></MetadataListItem>
        <MetadataListItem label="Received"><Timestamp value={s.created_at} format="date_time" color="primary" type="body" /></MetadataListItem>
        {s.context?.history && <MetadataListItem label="History"><Text type="body">{s.context.history}</Text></MetadataListItem>}
        {(s.priors?.length || 0) > 0 && (
          <MetadataListItem label="Same patient"><Text type="body">{s.priors!.length} other stud{s.priors!.length > 1 ? "ies" : "y"} of this patient</Text></MetadataListItem>
        )}
        <MetadataListItem label="Study ID"><Text type="body">{s.id}</Text></MetadataListItem>
      </MetadataList>
    </VStack>
  );
}

export default function Worklist() {
  const router = useRouter();
  const showToast = useToast();
  const [removed, setRemoved] = useState(false);
  const { studies, err, load } = useStudies(removed);
  const [query, setQuery] = useState("");
  const [examFilter, setExamFilter] = useState("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [dropped, setDropped] = useState<{ key: number; files: File[] }>({ key: 0, files: [] });
  const [dragging, setDragging] = useState(false);
  const [sheet, setSheet] = useState(false);
  const isNarrow = useMediaQuery("(max-width: 1024px)");
  const isPhone = useMediaQuery("(max-width: 640px)");
  const panel = useResizable({ defaultSize: 420, minSize: 340, maxSize: 560 });

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (studies || []).filter((s) =>
      (examFilter === "all" || (s.module || "chest_xray") === examFilter) &&
      (!q || `${s.label} ${exam(s)} ${s.id} ${reason(s)}`.toLowerCase().includes(q)));
  }, [studies, query, examFilter]);

  // reading order: the order the groups show them in
  const ordered = useMemo(() => GROUPS.flatMap((g) => inGroup(visible, g.key)), [visible]);
  const selected = (studies || []).find((s) => s.id === selectedId) ?? ordered[0] ?? null;

  const select = (id: string) => { setSelectedId(id); if (isNarrow) setSheet(true); };
  const open = (id: string) => router.push(`/studies/${id}`);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement;
      if (importing || /INPUT|TEXTAREA|SELECT/.test(t.tagName) || t.isContentEditable) return;
      if (!ordered.length) return;
      const i = Math.max(0, ordered.findIndex((s) => s.id === selected?.id));
      if (e.key === "ArrowDown" || e.key === "j") { e.preventDefault(); setSelectedId(ordered[Math.min(i + 1, ordered.length - 1)].id); }
      if (e.key === "ArrowUp" || e.key === "k") { e.preventDefault(); setSelectedId(ordered[Math.max(i - 1, 0)].id); }
      if (e.key === "Enter" && selected) router.push(`/studies/${selected.id}`);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [ordered, selected, importing, router]);

  // drop files anywhere on the worklist to import them
  useEffect(() => {
    const hasFiles = (e: DragEvent) => Array.from(e.dataTransfer?.types || []).includes("Files");
    const over = (e: DragEvent) => { if (hasFiles(e) && !importing) { e.preventDefault(); setDragging(true); } };
    const leave = (e: DragEvent) => { if (!e.relatedTarget) setDragging(false); };
    const drop = (e: DragEvent) => {
      if (!hasFiles(e) || importing) return;
      e.preventDefault();
      setDragging(false);
      const files = Array.from(e.dataTransfer!.files);
      if (files.length) { setDropped((d) => ({ key: d.key + 1, files })); setImporting(true); }
    };
    window.addEventListener("dragover", over);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragover", over);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop);
    };
  }, [importing]);

  // keep the selected study in view: after an upload it may sit further down, in another group
  useEffect(() => {
    document.querySelector('[role="main"] [aria-current="true"]')?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [selected?.id]);

  async function rerun(id: string) {
    await api.reanalyze(id);
    showToast({ body: "Analysis started again", uniqueID: `rerun-${id}` });
    load();
  }

  const counts = (k: Group) => (studies || []).filter((s) => group(s) === k).length;
  const inspector = selected ? <Inspector id={selected.id} summary={selected} onRerun={() => rerun(selected.id)} /> : null;

  return (
    <>
      <Layout
        height="fill"
        header={
          <LayoutHeader hasDivider>
            <HStack gap={3} vAlign="center" wrap="wrap">
              <StackItem size="fill">
                <VStack gap={0}>
                  <Heading level={1}>Worklist</Heading>
                  <Text type="supporting" color="secondary">
                    {!studies ? "Loading studies…" : removed
                      ? `${studies.length} removed from the worklist · open one to restore it`
                      : `${counts("first")} to read first · ${counts("analysing")} analysing · ${counts("attention")} need attention`}
                  </Text>
                </VStack>
              </StackItem>
              {isPhone ? (
                <Selector label="Filter by exam" isLabelHidden size="sm" value={examFilter} onChange={(v) => setExamFilter(v ?? "all")}
                  options={[{ value: "all", label: "All exams" }, ...Object.entries(EXAM).map(([value, label]) => ({ value, label }))]} />
              ) : (
                <SegmentedControl label="Filter by exam" value={examFilter} onChange={setExamFilter} size="sm">
                  <SegmentedControlItem label="All" value="all" />
                  {Object.entries(EXAM).map(([k, v]) => <SegmentedControlItem key={k} label={v} value={k} />)}
                </SegmentedControl>
              )}
              <Button label="Import study" variant="primary" icon={<Upload size={16} aria-hidden />} onClick={() => setImporting(true)} />
            </HStack>
          </LayoutHeader>
        }
        content={
          <LayoutContent role="main" padding={0}>
            <VStack gap={0} style={styles.fill}>
              <HStack style={styles.searchRow}>
                <StackItem size="fill">
                  <TextInput label="Search studies" isLabelHidden type="search" startIcon="search" hasClear
                    placeholder="Search by name, exam or finding" value={query} onChange={setQuery} />
                </StackItem>
                <ToggleButton size="sm" label="Removed" icon={<Archive size={16} aria-hidden />} isPressed={removed}
                  onPressedChange={(on) => { setRemoved(on); setSelectedId(null); }}
                  tooltip={removed ? "Back to the worklist" : "Studies removed from the worklist"}>Removed</ToggleButton>
              </HStack>
              {dragging && (
                <Banner status="info" title="Drop to import" description="DICOM files, a CT series or X-ray images: they open in the import dialog." />
              )}
              {err && <Banner status="error" title="Could not load the worklist" description={err} />}
              <StackItem size="fill" style={styles.rows}>
                {studies === null ? (
                  <VStack gap={2} style={styles.searchRow}>
                    {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} height={56} />)}
                  </VStack>
                ) : (
                  <Rows studies={visible} selectedId={isNarrow && !sheet ? null : selected?.id ?? null} onSelect={select} onOpen={open} />
                )}
              </StackItem>
            </VStack>
            {isNarrow && selected && (
              <BottomSheet isOpen={sheet} onOpenChange={setSheet} label={selected.label} padding={4}>{inspector}</BottomSheet>
            )}
          </LayoutContent>
        }
        end={isNarrow ? undefined : (
          <>
            <ResizeHandle direction="horizontal" hasDivider isAlwaysVisible={false} resizable={panel.props} label="Resize preview" />
            <LayoutPanel width={panel.size} padding={0} role="complementary" label="Study preview">
              {inspector ?? <EmptyState title="No study selected" description="Select a study to preview its image and AI findings." isCompact />}
            </LayoutPanel>
          </>
        )}
      />
      <ImportDialog key={dropped.key} initialFiles={dropped.files} isOpen={importing}
        onOpenChange={(open) => { setImporting(open); if (!open) setDropped((d) => ({ key: d.key + 1, files: [] })); }} onDone={(st) => {
        setSelectedId(st.id);
        if (isNarrow) setSheet(true);
        showToast({ body: `${st.label} uploaded: AI is reading it now`, uniqueID: `upload-${st.id}` });
        load();
      }} />
    </>
  );
}
