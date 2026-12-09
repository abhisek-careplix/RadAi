"use client";

/**
 * Study (Astryx `detail-page`): the header names the study, its priority and its actions, with previous and next in
 * worklist reading order; the image fills the page on black; a resizable panel holds Summary, Findings, Models,
 * Report and Activity. At 1024 px and below the panel stacks under the image.
 *
 * Keys: J next study · K previous · H evidence map · R regions · I invert · + and − zoom · 0 reset view.
 */
import { useCallback, useEffect, useState, type CSSProperties } from "react";
import { useParams, useRouter } from "next/navigation";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Divider } from "@astryxdesign/core/Divider";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { IconButton } from "@astryxdesign/core/IconButton";
import { HStack, Layout, LayoutContent, LayoutHeader, LayoutPanel, StackItem, VStack } from "@astryxdesign/core/Layout";
import { Link } from "@astryxdesign/core/Link";
import { ResizeHandle, useResizable } from "@astryxdesign/core/Resizable";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { useToast } from "@astryxdesign/core/Toast";
import { Token } from "@astryxdesign/core/Token";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { ArrowLeft, ChevronDown, ChevronUp, ExternalLink, FileSearch, RefreshCw, Upload } from "lucide-react";
import { Audit } from "@/components/audit";
import { CxrFindings, CxrSummary, ModelPanel } from "@/components/cxr";
import { ImportDialog } from "@/components/import-dialog";
import { ModuleSummary } from "@/components/module";
import { ReportEditor } from "@/components/report";
import { Priority } from "@/components/ui";
import { DEFAULT_VIEW, Viewer, ViewerToolbar, ZOOM, type View } from "@/components/viewer";
import { api, type Study } from "@/lib/api";
import { exam, needsSeries, readingOrder } from "@/lib/studies";

type TabKey = "summary" | "findings" | "models" | "report" | "activity";
const TAB_LABEL: Record<TabKey, string> = {
  summary: "Summary", findings: "Findings", models: "Models", report: "Report", activity: "Activity",
};

const styles: Record<string, CSSProperties> = {
  fill: { height: "100%", minHeight: 0 },
  tabs: { paddingInline: "var(--spacing-4)" },
  scroll: { overflowY: "auto", minHeight: 0 },
  body: { padding: "var(--spacing-4)" },
  waiting: { padding: "var(--spacing-10) var(--spacing-4)" },
};

function useStudy(id: string) {
  const [study, setStudy] = useState<Study | null>(null);
  const [err, setErr] = useState("");
  const load = useCallback(() => api.study(id).then((s) => { setStudy(s); setErr(""); }).catch((e) => setErr(e.message)), [id]);
  const status = study?.analysis?.status ?? study?.status;
  const panelBusy = Object.values(study?.analysis?.result?.panel || {}).some((p) => p.status === "running");
  const busy = status === "queued" || status === "running" || panelBusy;
  useEffect(() => {
    load();
    if (!busy) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [load, busy]);
  return { study, setStudy, err, load };
}

/** Where this study sits in the worklist's reading order, for previous and next. */
function useOrder(id: string) {
  const [order, setOrder] = useState<Study[]>([]);
  useEffect(() => { api.studies().then((all) => setOrder(readingOrder(all))).catch(() => {}); }, []);
  const i = order.findIndex((s) => s.id === id);
  return {
    prev: i > 0 ? order[i - 1] : null,
    next: i >= 0 && i < order.length - 1 ? order[i + 1] : null,
    index: i, total: order.length,
  };
}

function Insight({ study, tab, setTab, load, setStudy, next, onImport, onRerun }: {
  study: Study; tab: TabKey; setTab: (t: TabKey) => void; load: () => void; setStudy: (s: Study) => void;
  next: Study | null; onImport: () => void; onRerun: () => void;
}) {
  const a = study.analysis;
  const running = !a || a.status === "queued" || a.status === "running";
  const isCxr = !study.module || study.module === "chest_xray";
  const tabs: TabKey[] = isCxr ? ["summary", "findings", "models", "report", "activity"] : ["summary", "report", "activity"];
  const current = tabs.includes(tab) ? tab : "summary";

  let body: React.ReactNode;
  if (current === "activity") body = <Audit study={study} />;
  else if (running) {
    body = (
      <VStack gap={3} hAlign="center" style={styles.waiting}>
        <Spinner size="lg" />
        <Text type="label">AI engines are reading this study</Text>
        <Text type="supporting" color="secondary">The CarePlix Engine routes it through its validated models. Results appear here on their own.</Text>
      </VStack>
    );
  } else if (a!.status === "failed") {
    body = (
      <Banner status="error" title="Analysis failed" description={a!.error || "The engine stopped before it finished."}
        endContent={<Button size="sm" label="Re-run AI" onClick={onRerun} />} />
    );
  } else if (current === "summary") body = isCxr ? <CxrSummary study={study} /> : <ModuleSummary study={study} />;
  else if (current === "findings") body = <CxrFindings study={study} />;
  else if (current === "models") body = <ModelPanel study={study} reload={load} />;
  else body = <ReportEditor study={study} onSaved={setStudy} next={next} />;

  return (
    <VStack gap={0} style={styles.fill}>
      <VStack style={styles.tabs}>
        <TabList value={current} onChange={(v) => setTab(v as TabKey)} hasDivider layout="fill" size="sm">
          {tabs.map((t) => <Tab key={t} value={t} label={TAB_LABEL[t]} />)}
        </TabList>
      </VStack>
      <StackItem size="fill" style={styles.scroll}>
        <VStack gap={4} style={styles.body}>
          {needsSeries(study) && current === "summary" && (
            <Banner status="warning" collapsible={false} title="Upload the whole series"
              description="This CT has too few images for the AI to read. Import the series as a zip or all of its DICOM files."
              endContent={<Button size="sm" variant="primary" label="Import series" icon={<Upload size={14} aria-hidden />} onClick={onImport} />} />
          )}
          {body}
        </VStack>
      </StackItem>
    </VStack>
  );
}

function StudyPage({ id }: { id: string }) {
  const router = useRouter();
  const showToast = useToast();
  const { study, setStudy, err, load } = useStudy(id);
  const order = useOrder(id);
  const [tab, setTab] = useState<TabKey>("summary");
  const [view, setView] = useState<View>(DEFAULT_VIEW);
  const [importing, setImporting] = useState(false);
  const isNarrow = useMediaQuery("(max-width: 1024px)");
  const panel = useResizable({ defaultSize: 460, minSize: 360, maxSize: 680 });

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement;
      if (importing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (/INPUT|TEXTAREA|SELECT/.test(t.tagName) || t.isContentEditable || t.getAttribute("role") === "slider") return;
      const k = e.key.toLowerCase();
      if (k === "j" && order.next) router.push(`/studies/${order.next.id}`);
      else if (k === "k" && order.prev) router.push(`/studies/${order.prev.id}`);
      else if (k === "h") setView((v) => ({ ...v, heat: !v.heat }));
      else if (k === "r") setView((v) => ({ ...v, boxes: !v.boxes }));
      else if (k === "i") setView((v) => ({ ...v, invert: !v.invert }));
      else if (k === "+" || k === "=") setView((v) => ({ ...v, zoom: Math.min(ZOOM.max, v.zoom + ZOOM.step) }));
      else if (k === "-") setView((v) => ({ ...v, zoom: Math.max(ZOOM.min, v.zoom - ZOOM.step) }));
      else if (k === "0") setView((v) => ({ ...DEFAULT_VIEW, heat: v.heat, boxes: v.boxes }));
      else return;
      e.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [order.next, order.prev, router, importing]);

  async function rerun() {
    try {
      await api.reanalyze(id);
      showToast({ body: "Analysis started again", uniqueID: `rerun-${id}` });
      load();
    } catch (e) {
      showToast({ body: `Could not re-run: ${(e as Error).message}`, uniqueID: `rerun-${id}` });
    }
  }

  if (err && !study) {
    return (
      <VStack hAlign="center" style={styles.waiting}>
        <EmptyState icon={<FileSearch aria-hidden />} title="Study not available" description={err}
          actions={<Button label="Back to worklist" variant="primary" href="/" />} />
      </VStack>
    );
  }

  const running = study?.status === "queued" || study?.status === "running";
  const signed = study?.report_status === "reviewed";

  const header = (
    <LayoutHeader hasDivider>
      <VStack gap={1}>
        <Link href="/" color="secondary" type="supporting">
          <HStack gap={1} vAlign="center"><ArrowLeft size={14} aria-hidden />Worklist</HStack>
        </Link>
        <HStack gap={3} vAlign="center" wrap="wrap">
          <StackItem size="fill">
            {study ? (
              <VStack gap={1}>
                <HStack gap={3} vAlign="center" wrap="wrap">
                  <Heading level={1} maxLines={1}>{study.label}</Heading>
                  <Priority triage={study.triage} status={study.status} />
                  <Token size="sm" label={exam(study)} />
                  {signed && <Token size="sm" color="green" label="Signed" />}
                </HStack>
                <HStack gap={1} vAlign="center" wrap="wrap">
                  <Text type="supporting" color="secondary">
                    {study.source === "pacs" ? "Received from PACS" : "Uploaded"} ·
                  </Text>
                  <Timestamp value={study.created_at} format="date_time" />
                  <Text type="supporting" color="secondary">· {study.id}</Text>
                </HStack>
              </VStack>
            ) : (
              <VStack gap={2}><Skeleton height={28} width={280} /><Skeleton height={16} width={360} /></VStack>
            )}
          </StackItem>
          <HStack gap={2} vAlign="center" wrap="wrap">
            <HStack gap={1} vAlign="center">
              <IconButton variant="ghost" label="Previous study" tooltip="Previous study (K)" icon={<ChevronUp size={18} aria-hidden />}
                href={order.prev ? `/studies/${order.prev.id}` : undefined} isDisabled={!order.prev} />
              {order.index >= 0 && <Text type="supporting" color="secondary">{order.index + 1} of {order.total}</Text>}
              <IconButton variant="ghost" label="Next study" tooltip="Next study (J)" icon={<ChevronDown size={18} aria-hidden />}
                href={order.next ? `/studies/${order.next.id}` : undefined} isDisabled={!order.next} />
            </HStack>
            {study && (
              <Button label="Open in OHIF" variant="secondary" icon={<ExternalLink size={16} aria-hidden />} href={study.ohif_url} target="_blank" />
            )}
            <Button label="Re-run AI" variant="ghost" icon={<RefreshCw size={16} aria-hidden />} onClick={rerun} isDisabled={!study || running} />
          </HStack>
        </HStack>
      </VStack>
    </LayoutHeader>
  );

  const viewer = study ? (
    <>
      <Viewer study={study} view={view} setView={setView} height={isNarrow ? "min(52vh, 520px)" : "100%"} />
      <Divider />
      <ViewerToolbar study={study} view={view} setView={setView} />
    </>
  ) : <Skeleton height={isNarrow ? 360 : 600} />;

  const insight = study ? (
    <Insight study={study} tab={tab} setTab={setTab} load={load} setStudy={setStudy} next={order.next}
      onImport={() => setImporting(true)} onRerun={rerun} />
  ) : null;

  return (
    <>
      <Layout
        height="fill"
        header={header}
        content={
          <LayoutContent role="main" padding={0}>
            {isNarrow ? (
              <VStack gap={0}>
                {viewer}
                <Divider />
                {insight}
              </VStack>
            ) : (
              <VStack gap={0} style={styles.fill}>
                <StackItem size="fill" style={styles.fill}>
                  {study ? <Viewer study={study} view={view} setView={setView} height="100%" /> : <Skeleton height="100%" />}
                </StackItem>
                <Divider />
                {study && <ViewerToolbar study={study} view={view} setView={setView} />}
              </VStack>
            )}
          </LayoutContent>
        }
        end={isNarrow ? undefined : (
          <>
            <ResizeHandle direction="horizontal" hasDivider isAlwaysVisible={false} resizable={panel.props} label="Resize details panel" />
            <LayoutPanel width={panel.size} padding={0} role="complementary" label="Study details">{insight}</LayoutPanel>
          </>
        )}
      />
      <ImportDialog isOpen={importing} onOpenChange={setImporting} onDone={(st) => {
        showToast({ body: `${st.label} uploaded: AI is reading it now`, uniqueID: `upload-${st.id}` });
        router.push(`/studies/${st.id}`);
      }} />
    </>
  );
}

export default function StudyView() {
  const { id } = useParams<{ id: string }>();
  // one page per study: the viewer, tabs and draft start fresh when you move to the next study
  return <StudyPage key={id} id={id} />;
}
