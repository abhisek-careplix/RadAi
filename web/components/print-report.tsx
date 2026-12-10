"use client";

// A printable radiology report (print, or save as PDF from the print dialog): the study and patient header, the
// signed text and its addenda, the signature, any critical-result communication, and the AI disclosure.
// It has no app frame; the toolbar is hidden on paper. Opened with #print it opens the print dialog by itself.
import { useEffect, useState, type CSSProperties } from "react";
import { useParams } from "next/navigation";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Divider } from "@astryxdesign/core/Divider";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { FileSearch, Printer } from "lucide-react";
import { api, type Study } from "@/lib/api";
import { exam } from "@/lib/studies";

const styles: Record<string, CSSProperties> = {
  page: { maxWidth: 820, marginInline: "auto", padding: "var(--spacing-6) var(--spacing-4)" },
  text: { whiteSpace: "pre-wrap" },
};

/** The study id comes from the URL, so the page shell prerenders and the report streams in. */
export function PrintReport() {
  const { id } = useParams<{ id: string }>();
  const [study, setStudy] = useState<Study | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    api.study(id).then(setStudy).catch((e) => setErr((e as Error).message));
  }, [id]);
  useEffect(() => {
    if (!study) return;
    document.title = `${study.label} · report · CarePlix RadAI`;
    if (window.location.hash === "#print") {
      const t = setTimeout(() => window.print(), 400);
      return () => clearTimeout(t);
    }
  }, [study]);

  if (err) {
    return (
      <VStack hAlign="center" style={styles.page}>
        <EmptyState icon={<FileSearch aria-hidden />} title="Report not available" description={err} />
      </VStack>
    );
  }
  if (!study) return <VStack gap={3} style={styles.page}><Skeleton height={32} width={320} /><Skeleton height={400} /></VStack>;

  const rep = study.report;
  const signed = rep?.status === "reviewed";
  const c = study.context || {};
  const r = study.analysis?.result;
  const comms = study.communications || [];

  return (
    <VStack gap={4} style={styles.page}>
      <HStack gap={2} hAlign="end" data-print-hide="">
        <Button label="Back to the study" variant="secondary" href={`/studies/${study.id}`} />
        <Button label="Print or save PDF" variant="primary" icon={<Printer size={16} aria-hidden />} onClick={() => window.print()} />
      </HStack>
      {!signed && (
        <Banner status="warning" collapsible={false} title="Draft: not signed"
          description="This report has not been signed by a clinician and must not be used for care." />
      )}
      <Card padding={6} data-print-sheet="">
        <VStack gap={5}>
          <HStack gap={3} vAlign="start" wrap="wrap">
            <StackItem size="fill">
              <VStack gap={1}>
                <Text type="label" color="secondary">CarePlix RadAI · radiology report</Text>
                <Heading level={1}>{study.label}</Heading>
              </VStack>
            </StackItem>
            <Text type="supporting" color="secondary">Study {study.id}</Text>
          </HStack>
          <MetadataList columns={2} label={{ position: "start", width: 112 }}>
            <MetadataListItem label="Exam"><Text type="body">{exam(study)}{study.modality ? ` · ${study.modality}` : ""}</Text></MetadataListItem>
            <MetadataListItem label="Study date"><Text type="body">{c.study_date || new Date(study.created_at).toLocaleDateString()}</Text></MetadataListItem>
            <MetadataListItem label="Patient"><Text type="body">{[c.sex, c.age].filter(Boolean).join(", ") || "De-identified"}</Text></MetadataListItem>
            <MetadataListItem label="Accession"><Text type="body">{c.accession || "–"}</Text></MetadataListItem>
            {c.history && <MetadataListItem label="Clinical history"><Text type="body">{c.history}</Text></MetadataListItem>}
          </MetadataList>
          <Divider />
          <Text type="body" style={styles.text}>{rep?.text || "No report text."}</Text>
          {signed ? (
            <HStack gap={1} vAlign="center" wrap="wrap">
              <Text type="label">Signed by {rep!.reviewer}</Text>
              <Text type="supporting" color="secondary">·</Text>
              <Timestamp value={rep!.signed_at || rep!.updated_at} format="date_time" />
            </HStack>
          ) : <Text type="label">Not signed</Text>}
          {(rep?.addenda || []).map((a, i) => (
            <VStack gap={1} key={i}>
              <Divider />
              <HStack gap={1} vAlign="center" wrap="wrap">
                <Heading level={4}>Addendum {i + 1}</Heading>
                <Text type="supporting" color="secondary">· signed by {a.by} ·</Text>
                <Timestamp value={a.at} format="date_time" />
              </HStack>
              <Text type="body" style={styles.text}>{a.text}</Text>
            </VStack>
          ))}
          <Divider />
          {comms.length > 0 && (
            <VStack gap={1}>
              <Text type="label">Critical result communicated</Text>
              {comms.map((m, i) => (
                <HStack gap={1} vAlign="center" wrap="wrap" key={i}>
                  <Text type="supporting">{m.to}{m.role ? ` (${m.role})` : ""}, by {m.method}; recorded by {m.by} ·</Text>
                  <Timestamp value={m.at} format="date_time" />
                </HStack>
              ))}
            </VStack>
          )}
          <Text type="supporting" color="secondary">
            AI-assisted: the CarePlix Engine{r ? ` ${r.engine_version} (${r.mode} mode)` : ""} suggested a priority and drafted
            findings from verified model outputs. The signing clinician read the images and is responsible for this report.
            Research prototype, not a medical device.
          </Text>
        </VStack>
      </Card>
    </VStack>
  );
}
