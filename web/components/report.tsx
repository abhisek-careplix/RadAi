"use client";

// The report: MedGemma's draft from verified findings only, the engine's check of it, and sign-off as the signed-in
// account with a confirmation that the reader has seen the images. Leaving with unsaved edits asks first.
import { useEffect, useState } from "react";
import { AlertDialog } from "@astryxdesign/core/AlertDialog";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { useToast } from "@astryxdesign/core/Toast";
import { api, type Study } from "@/lib/api";
import { useMe } from "@/lib/me";

export function ReportEditor({ study, onSaved, next }: { study: Study; onSaved: (s: Study) => void; next?: Study | null }) {
  const me = useMe();
  const showToast = useToast();
  const [draft, setDraft] = useState<string | null>(null);
  const [reviewer, setReviewer] = useState("");
  const [busy, setBusy] = useState<"" | "draft" | "reviewed">("");
  const [confirm, setConfirm] = useState(false);
  const [err, setErr] = useState("");
  const signer = me.email || reviewer;
  const saved = study.report?.text ?? "";
  const text = draft ?? saved;
  const dirty = draft !== null && draft !== saved;
  const signed = study.report?.status === "reviewed";
  const unsupported = study.analysis?.result?.unsupported || [];

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  async function save(state: "draft" | "reviewed") {
    setBusy(state); setErr("");
    try {
      const s = await api.saveReport(study.id, { text, status: state, reviewer: signer });
      onSaved(s);
      setDraft(null);
      setConfirm(false);
      showToast({ body: state === "reviewed" ? `Report signed as ${signer}` : "Draft saved", uniqueID: `report-${study.id}` });
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  return (
    <VStack gap={4}>
      {signed && !dirty ? (
        <Banner status="success" collapsible={false}
          title={`Signed by ${study.report!.reviewer || "a clinician"}`}
          description={<Timestamp value={study.report!.updated_at} format="date_time" />}
          endContent={next ? <Button size="sm" variant="primary" label="Next study" href={`/studies/${next.id}`} /> : undefined} />
      ) : (
        <Banner status="info" collapsible={false} title="Draft written by MedGemma from the verified findings only"
          description="Edit it, and sign only after you have read the images yourself." />
      )}
      {unsupported.length > 0 && (
        <Banner status="warning" collapsible={false} title={`${unsupported.length} statement${unsupported.length > 1 ? "s are" : " is"} not backed by a verified finding`}
          description="Remove or correct these before signing.">
          <List density="compact">
            {unsupported.map((u, i) => <ListItem key={i} label={<Text type="body">&ldquo;{u.sentence}&rdquo;</Text>} description={u.concept} />)}
          </List>
        </Banner>
      )}
      <TextArea label="Report" value={text} onChange={(v) => setDraft(v)} rows={16}
        placeholder="No draft was produced for this study. Write the report here." />
      {!me.email && me.loaded && (
        <TextInput label="Your name" value={reviewer} onChange={setReviewer} placeholder="Name to sign the report with" />
      )}
      {err && <Banner status="error" title="Could not save the report" description={err} />}
      <HStack gap={2} vAlign="center" wrap="wrap">
        <StackItem size="fill">
          <Text type="supporting" color="secondary">
            {dirty ? "Unsaved changes" : study.report ? (signed ? "Signed" : "Draft saved") : "Not saved yet"}
            {signer ? ` · signing as ${signer}` : ""}
          </Text>
        </StackItem>
        <HStack gap={2}>
          <Button label="Save draft" variant="secondary" onClick={() => save("draft")} isLoading={busy === "draft"}
            isDisabled={!!busy || !dirty} />
          <Button label={signed && !dirty ? "Signed" : "Sign report"} variant="primary" onClick={() => setConfirm(true)}
            isDisabled={!!busy || !signer.trim() || !text.trim() || (signed && !dirty)} />
        </HStack>
      </HStack>
      <AlertDialog isOpen={confirm} onOpenChange={setConfirm} title="Sign this report?"
        description={`You are signing as ${signer}. Sign only after reading the images yourself. The signature is kept in the study's activity log.`}
        actionLabel="Sign report" actionVariant="primary" isActionLoading={busy === "reviewed"} onAction={() => save("reviewed")} />
    </VStack>
  );
}
