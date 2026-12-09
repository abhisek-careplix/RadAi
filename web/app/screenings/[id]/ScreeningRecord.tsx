"use client";

/**
 * One screening's record (Astryx `detail-page`): the decision and why, the cough result, the linked chest X-ray,
 * the answers recorded and the audit log. Frame: header (back link, reference, who and when) | sections in the
 * order the screening happened | a details panel, beside the sections on wide screens and below them at 1024 px.
 */
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Icon } from "@astryxdesign/core/Icon";
import { HStack, Layout, LayoutContent, LayoutHeader, LayoutPanel, Section, StackItem, VStack } from "@astryxdesign/core/Layout";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Thumbnail } from "@astryxdesign/core/Thumbnail";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { Token } from "@astryxdesign/core/Token";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { CoughSummary } from "@/components/screening";
import { ago, api, type Json, type Screening, type Study } from "@/lib/api";
import { thumb } from "@/lib/studies";

const XRAY_FILES = ".dcm,.dicom,image/png,image/jpeg,application/dicom";

/** Where the linked X-ray stands: a dot and a word, never the colour alone. */
function priority(st: Study): { label: string; variant: "accent" | "error" | "warning" | "neutral" | "success"; isPulsing?: boolean } {
  if (st.status === "queued" || st.status === "running") return { label: "Analysing", variant: "accent", isPulsing: true };
  if (st.status === "failed") return { label: "Failed", variant: "error" };
  if (!st.triage) return { label: "New", variant: "neutral" };
  if (st.triage.priority === "review first") return { label: "Review first", variant: "error" };
  if (st.triage.priority === "check image") return { label: "Check image", variant: "warning" };
  return { label: "Routine", variant: "success" };
}

/** "screening_created" -> "Screening created". */
const sentence = (kind: string) => kind.charAt(0).toUpperCase() + kind.slice(1).replace(/_/g, " ");

function Back() {
  return (
    <Link href="/screenings" color="secondary">
      <HStack gap={1} vAlign="center">
        <Icon icon="chevronLeft" size="sm" color="inherit" />
        Screenings
      </HStack>
    </Link>
  );
}

/** The record's shape while it loads; also the page's Suspense fallback. */
export function RecordLoading() {
  return (
    <Layout
      height="fill"
      contentWidth={1000}
      defaultHasDividers
      header={
        <LayoutHeader hasDivider padding={4}>
          <VStack gap={2}>
            <Back />
            <Skeleton height={32} width={220} />
            <Skeleton height={16} width={320} index={1} />
          </VStack>
        </LayoutHeader>
      }
      content={
        <LayoutContent role="main" label="Loading the screening">
          <VStack gap={4}>
            {[0, 1, 2].map((i) => <Skeleton key={i} height={i ? 120 : 200} index={i} />)}
          </VStack>
        </LayoutContent>
      }
    />
  );
}

function Details({ s }: { s: Screening }) {
  return (
    <MetadataList columns="single" label={{ position: "start", width: 112 }}>
      <MetadataListItem label="Reference"><Text>{s.person_ref || "Not recorded"}</Text></MetadataListItem>
      <MetadataListItem label="Age"><Text>{s.intake.age ?? "?"} years</Text></MetadataListItem>
      <MetadataListItem label="Sex"><Text>{s.intake.sex || "Not recorded"}</Text></MetadataListItem>
      <MetadataListItem label="Site"><Text>{s.site || "No site"}</Text></MetadataListItem>
      <MetadataListItem label="Health worker"><Text>{s.collected_by || "Unknown worker"}</Text></MetadataListItem>
      <MetadataListItem label="Screened"><Timestamp value={s.created_at} format="date_time" color="primary" type="body" /></MetadataListItem>
      <MetadataListItem label="Updated"><Timestamp value={s.updated_at} format="date_time" color="primary" type="body" /></MetadataListItem>
      <MetadataListItem label="Engine"><Text>{s.result.audit?.engine_version ?? "–"} · {s.result.audit?.mode ?? "–"}</Text></MetadataListItem>
      <MetadataListItem label="Screening ID"><Text>{s.id}</Text></MetadataListItem>
    </MetadataList>
  );
}

export default function ScreeningRecord() {
  const { id } = useParams<{ id: string }>();
  const [s, setS] = useState<Screening | null>(null);
  const [audit, setAudit] = useState<Json[]>([]);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const xray = useRef<HTMLInputElement>(null);
  const isNarrow = useMediaQuery("(max-width: 1024px)", true);

  useEffect(() => {
    api.screening(id).then(setS).catch((e) => setErr(e.message));
    api.screeningAudit(id).then(setAudit).catch(() => {});
  }, [id]);

  async function addXray(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true);
    setErr("");
    try {
      setS(await api.screeningXray(id, files[0]));
      setAudit(await api.screeningAudit(id));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!s && err) {
    return (
      <Layout
        height="fill"
        contentWidth={1000}
        content={
          <LayoutContent role="main">
            <VStack gap={4}>
              <Back />
              <Banner status="error" title="Could not open this screening" description={`${err}. Go back to the list and open it again.`} />
            </VStack>
          </LayoutContent>
        }
      />
    );
  }
  if (!s) return <RecordLoading />;

  const r = s.result;
  const st = s.study;
  const isXray = r.decision === "xray";
  const p = st ? priority(st) : null;

  return (
    <Layout
      height="fill"
      contentWidth={1000}
      defaultHasDividers
      header={
        <LayoutHeader hasDivider padding={4}>
          <VStack gap={1}>
            <Back />
            <HStack gap={3} vAlign="center" wrap="wrap">
              <Heading level={1} maxLines={1}>{s.person_ref || "Screening"}</Heading>
              <Token color={isXray ? "blue" : "green"} label={isXray ? "X-ray suggested" : "No X-ray suggested"} />
            </HStack>
            <Text color="secondary">
              {s.intake.age ?? "?"} years · {s.intake.sex || "sex not recorded"} · {s.site || "no site"} ·{" "}
              {s.collected_by || "unknown worker"} · {ago(s.created_at)}
            </Text>
          </VStack>
        </LayoutHeader>
      }
      content={
        <LayoutContent role="main">
          <VStack gap={4}>
            {err && <Banner status="error" title="Could not add the X-ray" description={`${err}. Try the file again.`} />}

            <Section>
              <VStack gap={4}>
                <HStack gap={2} vAlign="center" wrap="wrap">
                  <StackItem size="fill"><Heading level={2}>Step 1 · Screen</Heading></StackItem>
                  <Text type="supporting" color="secondary">Engine {r.audit?.engine_version ?? ""}</Text>
                </HStack>
                <Card variant={isXray ? "blue" : "green"} padding={4}>
                  <VStack gap={2}>
                    <Heading level={3}>{r.headline}</Heading>
                    {r.reasons.length > 0 && (
                      <List density="compact" listStyle="disc">
                        {r.reasons.map((x) => <ListItem key={x} label={<Text>{x}</Text>} />)}
                      </List>
                    )}
                    <Text>{r.advice}</Text>
                  </VStack>
                </Card>
                <CoughSummary s={s} />
                {s.has_audio && (
                  <VStack gap={1}>
                    <Text type="label">Cough recording</Text>
                    {/* native player: there is no Astryx audio component */}
                    <audio controls preload="none" src={`/api/screenings/${s.id}/cough-audio`} />
                  </VStack>
                )}
                {r.notes.length > 0 && (
                  <VStack gap={1}>{r.notes.map((n) => <Text key={n} type="supporting" color="secondary">{n}</Text>)}</VStack>
                )}
              </VStack>
            </Section>

            <Section>
              <VStack gap={3}>
                <Heading level={2}>Step 2 · Chest X-ray</Heading>
                {st && p ? (
                  <List hasDividers edge="outset">
                    <ListItem
                      href={`/studies/${st.id}`}
                      label={st.label}
                      description={`${ago(st.created_at)} · ${st.tb ? `TB score ${st.tb.score.toFixed(2)} (${st.tb.call})` : "reading…"}`}
                      startContent={<Thumbnail src={thumb(st.id, 128)} alt="Chest X-ray" label={st.label} />}
                      endContent={
                        <HStack gap={2} vAlign="center">
                          <StatusDot variant={p.variant} label={p.label} isPulsing={p.isPulsing} />
                          <Text>{p.label}</Text>
                        </HStack>
                      }
                    />
                  </List>
                ) : (
                  <HStack gap={3} vAlign="center" wrap="wrap">
                    <StackItem size="fill">
                      <Text color="secondary">{isXray ? "X-ray suggested and not done yet." : "No X-ray suggested."}</Text>
                    </StackItem>
                    <Button label={busy ? "Uploading…" : "Add X-ray"} variant={isXray ? "primary" : "secondary"} size="lg"
                      icon={<Icon icon="upload" />} isLoading={busy} onClick={() => xray.current?.click()} />
                    {/* the native file picker: a hidden input the button opens */}
                    <input ref={xray} type="file" hidden accept={XRAY_FILES} onChange={(e) => addXray(e.target.files)} />
                  </HStack>
                )}
              </VStack>
            </Section>

            <Section>
              <VStack gap={3}>
                <Heading level={2}>Answers recorded</Heading>
                <MetadataList columns="single" label={{ position: "start", width: 112 }}>
                  <MetadataListItem label="Symptoms">
                    <Text>{r.symptoms_present.length ? r.symptoms_present.join(", ") : "None"}</Text>
                  </MetadataListItem>
                  {s.intake.symptoms.cough_weeks ? (
                    <MetadataListItem label="Cough"><Text>{String(s.intake.symptoms.cough_weeks)} weeks</Text></MetadataListItem>
                  ) : null}
                  <MetadataListItem label="Risk groups">
                    <Text>{r.risk_groups.length ? r.risk_groups.join(", ") : "None"}</Text>
                  </MetadataListItem>
                </MetadataList>
              </VStack>
            </Section>

            <Section>
              <VStack gap={3}>
                <Heading level={2}>Audit log</Heading>
                {audit.length ? (
                  <List density="compact" hasDividers edge="outset">
                    {audit.map((e, i) => (
                      <ListItem key={i} label={sentence(String(e.kind))} description={e.actor}
                        endContent={<Timestamp value={e.at} format="date_time" hasTooltip={false} />} />
                    ))}
                  </List>
                ) : (
                  <Text type="supporting" color="secondary">No audit entries yet.</Text>
                )}
                <Text type="supporting" color="secondary">Rules: {r.audit?.rules}</Text>
              </VStack>
            </Section>

            {isNarrow && (
              <Section>
                <VStack gap={3}>
                  <Heading level={2}>Details</Heading>
                  <Details s={s} />
                </VStack>
              </Section>
            )}
          </VStack>
        </LayoutContent>
      }
      end={isNarrow ? undefined : (
        <LayoutPanel width={320} padding={4} role="complementary" label="Screening details">
          <VStack gap={3}>
            <Heading level={2}>Details</Heading>
            <Details s={s} />
          </VStack>
        </LayoutPanel>
      )}
    />
  );
}
