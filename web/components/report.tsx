"use client";

// The report. Draft: MedGemma's text from verified findings only (or a normal template), the engine's check of it,
// and sign-off as the signed-in account after a confirmation. Signed: the text is final and read-only; corrections
// are signed, dated addenda. Print or save as PDF from either state. Leaving with unsaved edits asks first.
import { useEffect, useState, type CSSProperties } from "react";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { DropdownMenu } from "@astryxdesign/core/DropdownMenu";
import { Heading, Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { useToast } from "@astryxdesign/core/Toast";
import { Printer } from "lucide-react";
import { api, type Study } from "@/lib/api";
import { useMe } from "@/lib/me";
import { exam } from "@/lib/studies";

const styles: Record<string, CSSProperties> = { text: { whiteSpace: "pre-wrap" } };

/** Normal-report templates: the reader edits from a normal baseline when the AI draft is not useful. */
const NORMAL: Record<string, string> = {
  chest_xray: `FINDINGS:
The lungs are clear. No focal consolidation, cavitation, pleural effusion or pneumothorax.
Heart size is normal. Mediastinal and hilar contours are normal.
No acute bony abnormality.

IMPRESSION:
No acute cardiopulmonary abnormality. No radiographic features of active tuberculosis.`,
  head_ct: `FINDINGS:
No intracranial haemorrhage, mass effect or midline shift.
Grey-white matter differentiation is preserved. No established territorial infarct.
Ventricles and sulci are normal for age. Basal cisterns are patent.
No calvarial fracture. Visualised paranasal sinuses and mastoid air cells are clear.

IMPRESSION:
No acute intracranial abnormality.`,
  chest_ct: `FINDINGS:
Lungs: no pulmonary nodule, mass or consolidation. No interstitial abnormality.
Pleura: no effusion or pneumothorax.
Mediastinum: no lymphadenopathy. Heart and great vessels are normal in size.
Upper abdomen: unremarkable within the field of view.
Bones: no aggressive osseous lesion.

IMPRESSION:
No significant abnormality. No pulmonary nodule needing follow-up.`,
  msk_xray: `FINDINGS:
No acute fracture or dislocation. Joint spaces are preserved. Bone density is normal. Soft tissues are unremarkable.

IMPRESSION:
No acute bony abnormality.`,
};

function template(study: Study, key: string): string {
  if (key === "ai") return study.analysis?.result?.report || "";
  const c = study.context || {};
  const head = [`EXAMINATION: ${c.description || exam(study)}${c.study_date ? `, ${c.study_date}` : ""}.`,
    `CLINICAL HISTORY: ${c.history || ""}`].join("\n");
  return `${head}\n\n${NORMAL[study.module || "chest_xray"] || NORMAL.chest_xray}`;
}

export function printReport(id: string) {
  window.open(`/studies/${id}/print#print`, "_blank", "noopener");
}

const CONCEPT: Record<string, string> = { nodule_mass: "Nodule or mass", midline_shift: "Midline shift" };
/** "nodule_mass" -> "Nodule or mass": the finding a sentence mentions, in words. */
function concept(c: string): string {
  const s = CONCEPT[c] ?? c.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function ReportEditor({ study, onSaved, next }: { study: Study; onSaved: (s: Study) => void; next?: Study | null }) {
  const signed = study.report?.status === "reviewed";
  return signed
    ? <SignedReport study={study} onSaved={onSaved} next={next} />
    : <DraftReport study={study} onSaved={onSaved} />;
}

function DraftReport({ study, onSaved }: { study: Study; onSaved: (s: Study) => void }) {
  const me = useMe();
  const showToast = useToast();
  const [draft, setDraft] = useState<string | null>(null);
  const [reviewer, setReviewer] = useState("");
  const [busy, setBusy] = useState<"" | "draft" | "reviewed">("");
  const [confirm, setConfirm] = useState(false);
  const [replaceWith, setReplaceWith] = useState<string | null>(null);
  const [err, setErr] = useState("");
  const signer = me.email || reviewer;
  const saved = study.report?.text ?? "";
  const text = draft ?? saved;
  const dirty = draft !== null && draft !== saved;
  const unsupported = study.analysis?.result?.unsupported || [];
  const hasAi = !!study.analysis?.result?.report;
  // the AI actually drafted it (not just the "no AI draft" placeholder) and the text started from that draft
  const aiDrafted = !!study.analysis?.result?.report_parts && (study.report?.source || "ai") === "ai";
  const [source, setSource] = useState<string | null>(null);  // what the editor's text started from
  const [pendingSource, setPendingSource] = useState<string | null>(null);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  async function save(state: "draft" | "reviewed") {
    setBusy(state); setErr("");
    try {
      const s = await api.saveReport(study.id, {
        text, status: state, reviewer: signer, source: source ?? study.report?.source ?? (text.trim() ? "manual" : ""),
      });
      onSaved(s);
      setDraft(null);
      setConfirm(false);
      showToast({ body: state === "reviewed" ? `Report signed as ${signer}` : "Draft saved", uniqueID: `report-${study.id}` });
    } catch (e) {
      setErr((e as Error).message);
      setConfirm(false);
    } finally {
      setBusy("");
    }
  }

  function applyTemplate(key: string) {
    const next = template(study, key);
    const from = key === "ai" ? "ai" : "template";
    if (text.trim() && text.trim() !== next.trim()) { setReplaceWith(next); setPendingSource(from); }
    else { setDraft(next); setSource(from); }
  }

  return (
    <VStack gap={4}>
      <Banner status="info" collapsible={false}
        title={aiDrafted ? "AI-assisted draft, from the AI's flagged findings only" : "No AI draft for this study"}
        description="Edit it, and sign only after you have read the images yourself." />
      {unsupported.length > 0 && (
        <Banner status="warning" collapsible={false} title={`${unsupported.length} statement${unsupported.length > 1 ? "s are" : " is"} not backed by an AI finding`}
          description="Remove or correct these before signing.">
          <List density="compact">
            {unsupported.map((u, i) => <ListItem key={i} label={<Text type="body">&ldquo;{u.sentence}&rdquo;</Text>} description={concept(u.concept)} />)}
          </List>
        </Banner>
      )}
      <HStack gap={2} vAlign="end" wrap="wrap">
        <StackItem size="fill">
          <DropdownMenu button={{ label: "Start from a template", size: "sm", variant: "secondary" }}
            items={[
              ...(hasAi ? [{ label: "The AI draft", onClick: () => applyTemplate("ai") }] : []),
              { label: `Normal report: ${exam(study)}`, onClick: () => applyTemplate("normal") },
            ]} />
        </StackItem>
        <Button size="sm" variant="ghost" label="Print or save PDF" icon={<Printer size={14} aria-hidden />}
          onClick={() => printReport(study.id)} isDisabled={dirty} tooltip={dirty ? "Save the draft first" : undefined} />
      </HStack>
      <TextArea label="Report" value={text} onChange={(v) => setDraft(v)} rows={16}
        placeholder="Write the report here, or start from a template." />
      {!me.email && me.loaded && (
        <TextInput label="Your name" value={reviewer} onChange={setReviewer} placeholder="Name to sign the report with" />
      )}
      {err && <Banner status="error" title="Could not save the report" description={err} />}
      <HStack gap={2} vAlign="center" wrap="wrap">
        <StackItem size="fill">
          <Text type="supporting" color="secondary">
            {dirty ? "Unsaved changes" : study.report?.reviewer ? `Draft saved by ${study.report.reviewer}` : study.report ? "AI draft, not edited yet" : "Not saved yet"}
            {signer ? ` · signing as ${signer}` : ""}
          </Text>
        </StackItem>
        <HStack gap={2}>
          <Button label="Save draft" variant="secondary" onClick={() => save("draft")} isLoading={busy === "draft"}
            isDisabled={!!busy || !dirty} />
          <Button label="Sign report" variant="primary" onClick={() => setConfirm(true)}
            isDisabled={!!busy || !signer.trim() || !text.trim()} />
        </HStack>
      </HStack>
      <AlertDialog isOpen={confirm} onOpenChange={setConfirm} title="Sign this report?"
        description={`You are signing as ${signer}. Sign only after reading the images yourself. A signed report is final: later changes are added as signed addenda.`}
        actionLabel="Sign report" actionVariant="primary" isActionLoading={busy === "reviewed"} onAction={() => save("reviewed")} />
      <AlertDialog isOpen={replaceWith !== null} onOpenChange={(o) => !o && setReplaceWith(null)} title="Replace the report text?"
        description="The text in the editor will be replaced by the template. Your current text is not kept."
        actionLabel="Replace" onAction={() => { setDraft(replaceWith); setSource(pendingSource); setReplaceWith(null); }} />
    </VStack>
  );
}

function SignedReport({ study, onSaved, next }: { study: Study; onSaved: (s: Study) => void; next?: Study | null }) {
  const me = useMe();
  const showToast = useToast();
  const rep = study.report!;
  const [adding, setAdding] = useState(false);
  const [text, setText] = useState("");
  const [by, setBy] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const signer = me.email || by;
  const addenda = rep.addenda || [];

  useEffect(() => {
    if (!text.trim()) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [text]);

  async function sign() {
    setBusy(true); setErr("");
    try {
      const s = await api.addendum(study.id, { text: text.trim(), by: signer });
      onSaved(s);
      setText(""); setAdding(false);
      showToast({ body: `Addendum signed as ${signer}`, uniqueID: `addendum-${study.id}` });
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
      setConfirm(false);
    }
  }

  return (
    <VStack gap={4}>
      <Banner status="success" collapsible={false}
        title={`Signed by ${rep.reviewer || "a clinician"}`}
        description={<Timestamp value={rep.signed_at || rep.updated_at} format="date_time" />}
        endContent={
          <HStack gap={2}>
            <Button size="sm" variant="secondary" label="Print or save PDF" icon={<Printer size={14} aria-hidden />} onClick={() => printReport(study.id)} />
            {next && <Button size="sm" variant="primary" label="Next study" href={`/studies/${next.id}`} />}
          </HStack>
        } />
      <Card padding={4}>
        <Text type="body" style={styles.text}>{rep.text}</Text>
      </Card>
      {addenda.map((a, i) => (
        <Card key={i} padding={4}>
          <VStack gap={2}>
            <HStack gap={1} vAlign="center" wrap="wrap">
              <Heading level={4}>Addendum {i + 1}</Heading>
              <Text type="supporting" color="secondary">· {a.by} ·</Text>
              <Timestamp value={a.at} format="date_time" />
            </HStack>
            <Text type="body" style={styles.text}>{a.text}</Text>
          </VStack>
        </Card>
      ))}
      {adding ? (
        <VStack gap={3}>
          <TextArea label={`Addendum ${addenda.length + 1}`} value={text} onChange={setText} rows={5} hasAutoFocus
            placeholder="For example: Comparison with the prior study of 2 June shows the nodule is unchanged." />
          {!me.email && me.loaded && (
            <TextInput label="Your name" value={by} onChange={setBy} placeholder="Name to sign the addendum with" />
          )}
          {err && <Banner status="error" title="Could not add the addendum" description={err} />}
          <HStack gap={2} hAlign="end">
            <Button label="Cancel" variant="secondary" onClick={() => { setAdding(false); setText(""); }} isDisabled={busy} />
            <Button label="Sign addendum" variant="primary" onClick={() => setConfirm(true)} isDisabled={busy || !text.trim() || !signer.trim()} />
          </HStack>
        </VStack>
      ) : (
        <HStack gap={2} vAlign="center" wrap="wrap">
          <StackItem size="fill">
            <Text type="supporting" color="secondary">The signed report is final. To correct or add to it, sign an addendum.</Text>
          </StackItem>
          <Button label="Add addendum" variant="secondary" onClick={() => setAdding(true)} />
        </HStack>
      )}
      <AlertDialog isOpen={confirm} onOpenChange={setConfirm} title="Sign this addendum?"
        description={`You are signing as ${signer}. The addendum is added under the signed report with today's date; neither can be changed afterwards.`}
        actionLabel="Sign addendum" actionVariant="primary" isActionLoading={busy} onAction={sign} />
    </VStack>
  );
}
