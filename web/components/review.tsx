"use client";

// The radiologist's side of a study: a verdict on every AI output, closed-loop communication of a critical result,
// their own follow-up recommendations, earlier studies of the same patient, and the keyboard shortcuts.
// The study page provides a ReviewContext; outside it (the worklist preview) these render nothing.
import { createContext, useContext, useEffect, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { Kbd } from "@astryxdesign/core/Kbd";
import { HStack, Layout, LayoutContent, LayoutFooter, StackItem, VStack } from "@astryxdesign/core/Layout";
import { List, ListItem } from "@astryxdesign/core/List";
import { SegmentedControl, SegmentedControlItem } from "@astryxdesign/core/SegmentedControl";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Thumbnail } from "@astryxdesign/core/Thumbnail";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { ToggleButton } from "@astryxdesign/core/ToggleButton";
import { Token } from "@astryxdesign/core/Token";
import { useToast } from "@astryxdesign/core/Toast";
import { Check, Columns2, X } from "lucide-react";
import { Section } from "@/components/ui";
import { api, type DicomContext, type FollowUp, type Study } from "@/lib/api";
import { exam, thumb } from "@/lib/studies";

export type Review = {
  study: Study;
  update: (patch: Partial<Study>) => void;
  /** the signed-in account; verdicts and communications are recorded against it */
  me: string;
  openCritical: () => void;
  openFollowUp: () => void;
  compare: string | null;
  setCompare: (id: string | null) => void;
  /** side by side needs a wide screen */
  canCompare: boolean;
  /** bumps when a follow-up is added, so lists reload */
  followups: number;
  /** CT: show slice n in the viewer (absent for studies that are not a slice stack) */
  showSlice?: (n: number) => void;
};

const ReviewContext = createContext<Review | null>(null);
export const ReviewProvider = ReviewContext.Provider;
export const useReview = () => useContext(ReviewContext);

/** "Female · 54 y · 2026-11-30 · CT HEAD WO · AP" from the DICOM header (empty fields left out; the description only
 * when it says more than the study's name; "0 y" is the usual de-identification placeholder, not an age). */
export function contextLine(c?: DicomContext, label = ""): string {
  if (!c) return "";
  const what = c.description && c.description !== label ? c.description : "";
  return [c.sex, c.age === "0 y" ? "" : c.age, c.study_date, what, c.view].filter(Boolean).join(" · ");
}

const short = (email: string) => email.split("@")[0];

/** Agree or disagree with one AI output. Disagreeing asks (optionally) what the AI got wrong. */
export function Verdict({ item, what }: { item: string; what?: string }) {
  const rv = useReview();
  const showToast = useToast();
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  if (!rv) return null;
  const all = (rv.study.feedback || []).filter((f) => f.item === item);
  const mine = all.find((f) => f.reader === rv.me);
  const others = all.filter((f) => f.reader !== rv.me);
  const name = what || item;

  async function set(verdict: "agree" | "disagree" | "", text = "") {
    setBusy(true);
    try {
      const r = await api.feedback(rv!.study.id, { item, verdict, note: text });
      rv!.update({ feedback: r.feedback });
      setNote(null);
    } catch (e) {
      showToast({ body: `Could not save your verdict: ${(e as Error).message}`, uniqueID: `verdict-${item}` });
    } finally {
      setBusy(false);
    }
  }

  return (
    <VStack gap={1}>
      <HStack gap={1} vAlign="center" wrap="wrap">
        <Text type="supporting" color="secondary">Your read</Text>
        <ToggleButton size="sm" label={`Agree with ${name}`} icon={<Check size={14} aria-hidden />}
          isPressed={mine?.verdict === "agree"} isDisabled={busy || !rv.me}
          tooltip={rv.me ? `Agree with ${name}` : "Sign in to record your read"}
          onPressedChange={(p) => set(p ? "agree" : "")}>Agree</ToggleButton>
        <ToggleButton size="sm" label={`Disagree with ${name}`} icon={<X size={14} aria-hidden />}
          isPressed={mine?.verdict === "disagree"} isDisabled={busy || !rv.me}
          tooltip={rv.me ? `Disagree with ${name}` : "Sign in to record your read"}
          onPressedChange={(p) => set(p ? "disagree" : "")}>Disagree</ToggleButton>
        {others.length > 0 && (
          <Text type="supporting" color="secondary">
            · {others.map((o) => `${short(o.reader)} ${o.verdict === "agree" ? "agreed" : "disagreed"}`).join(", ")}
          </Text>
        )}
      </HStack>
      {mine?.verdict === "disagree" && (
        <HStack gap={2} vAlign="center">
          <StackItem size="fill">
            <TextInput size="sm" label={`What the AI got wrong about ${name}`} isLabelHidden
              placeholder="What did the AI get wrong? (optional)" value={note ?? mine.note} onChange={setNote}
              onEnter={() => note !== null && set("disagree", note)} isDisabled={busy} />
          </StackItem>
          {note !== null && note !== mine.note && (
            <Button size="sm" variant="secondary" label="Save note" onClick={() => set("disagree", note)} isLoading={busy} />
          )}
        </HStack>
      )}
    </VStack>
  );
}

const METHODS = [
  { value: "phone", label: "Phone" }, { value: "in person", label: "In person" },
  { value: "secure message", label: "Secure message" }, { value: "other", label: "Other" },
];
const ROLES = ["Referring clinician", "Emergency physician", "Ward doctor", "Nurse in charge", "Family doctor", "Other"]
  .map((r) => ({ value: r, label: r }));

/** Critical results: prompt on "review first" studies, and show who was told once it is recorded. */
export function CriticalResult() {
  const rv = useReview();
  if (!rv) return null;
  const comms = rv.study.communications || [];
  const urgent = !!rv.study.triage?.critical;  // time-critical only; "Record a critical result" stays in the menu
  if (!comms.length && !urgent) return null;
  if (!comms.length) {
    return (
      <Banner status="warning" collapsible={false} title="Is this a critical result?"
        description="If it needs action now, tell the care team directly, then record who you told."
        endContent={<Button size="sm" variant="primary" label="Record who I told" onClick={rv.openCritical} />} />
    );
  }
  return (
    <Banner status="success" collapsible={false} title="Result passed on to the care team"
      endContent={<Button size="sm" variant="secondary" label="Record another" onClick={rv.openCritical} />}>
      <List density="compact">
        {comms.map((c, i) => (
          <ListItem key={i} align="start"
            label={<Text type="body">{c.to}{c.role ? ` (${c.role})` : ""} · {c.method}</Text>}
            description={
              <VStack gap={0}>
                <HStack gap={1} vAlign="center" wrap="wrap">
                  <Timestamp value={c.at} format="date_time" />
                  <Text type="supporting" color="secondary">· recorded by {c.by}</Text>
                </HStack>
                {c.note && <Text type="supporting" color="secondary">{c.note}</Text>}
              </VStack>
            } />
        ))}
      </List>
    </Banner>
  );
}

export function CriticalResultDialog({ isOpen, onOpenChange }: { isOpen: boolean; onOpenChange: (o: boolean) => void }) {
  const rv = useReview();
  const showToast = useToast();
  const [to, setTo] = useState("");
  const [role, setRole] = useState(ROLES[0].value);
  const [method, setMethod] = useState("phone");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  if (!rv) return null;

  async function save() {
    setBusy(true); setErr("");
    try {
      const r = await api.communicate(rv!.study.id, { to: to.trim(), role, method, note: note.trim() });
      rv!.update({ communications: r.communications, communicated_at: r.communications.at(-1)?.at ?? null });
      showToast({ body: `Recorded: result passed to ${to.trim()}`, uniqueID: `comm-${rv!.study.id}` });
      setTo(""); setNote("");
      onOpenChange(false);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog isOpen={isOpen} onOpenChange={onOpenChange} purpose="form">
      <Layout height="auto"
        header={<DialogHeader title="Record a critical result" onOpenChange={onOpenChange} />}
        content={
          <LayoutContent>
            <VStack gap={4}>
              <Text type="body" color="secondary">
                Tell the care team directly first. This records who you told, how and when, in the study&apos;s activity log.
              </Text>
              <TextInput label="Who you told" value={to} onChange={setTo} placeholder="Name of the person" isRequired hasAutoFocus />
              <Selector label="Their role" options={ROLES} value={role} onChange={(v) => setRole(v ?? ROLES[0].value)} />
              <SegmentedControl label="How" value={method} onChange={setMethod} size="sm">
                {METHODS.map((m) => <SegmentedControlItem key={m.value} label={m.label} value={m.value} />)}
              </SegmentedControl>
              <TextArea label="Note" isOptional rows={3} value={note} onChange={setNote}
                placeholder="For example: read back and confirmed; advised urgent neurosurgical review" />
              {err && <Banner status="error" title="Not recorded" description={err} />}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider>
            <HStack gap={2} hAlign="end">
              <Button label="Cancel" variant="secondary" onClick={() => onOpenChange(false)} isDisabled={busy} />
              <Button label="Record" variant="primary" onClick={save} isLoading={busy} isDisabled={busy || !to.trim()} />
            </HStack>
          </LayoutFooter>
        } />
    </Dialog>
  );
}

const REMOVE_REASONS = [
  { value: "Duplicate of another study", label: "Duplicate of another study" },
  { value: "Test or demo study", label: "Test or demo study" },
  { value: "Wrong patient or wrong study", label: "Wrong patient or wrong study" },
  { value: "Not a study RadAI reads", label: "Not a study RadAI reads" },
  { value: "Other", label: "Other" },
];

/** Take a study off the worklist. Nothing is deleted: images, AI results, report and activity stay, and it can be
 * restored from the study page. */
export function RemoveDialog({ isOpen, onOpenChange, onRemoved }: {
  isOpen: boolean; onOpenChange: (o: boolean) => void; onRemoved: (st: Study) => void;
}) {
  const rv = useReview();
  const [why, setWhy] = useState("Duplicate of another study");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  if (!rv) return null;
  const reason = [why === "Other" ? "" : why, note.trim()].filter(Boolean).join(": ");

  async function remove() {
    setBusy(true); setErr("");
    try {
      onRemoved(await api.archive(rv!.study.id, reason));
      setNote("");
      onOpenChange(false);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog isOpen={isOpen} onOpenChange={onOpenChange} purpose="form">
      <Layout height="auto"
        header={<DialogHeader title="Remove from the worklist" onOpenChange={onOpenChange} />}
        content={
          <LayoutContent>
            <VStack gap={4}>
              <Selector label="Why" options={REMOVE_REASONS} value={why} onChange={(v) => setWhy(v ?? "Other")} />
              <TextArea label={why === "Other" ? "Reason" : "Note"} isOptional={why !== "Other"} rows={2} value={note}
                onChange={setNote} placeholder="For example: same images as the study received at 09:14" />
              <Text type="supporting" color="secondary">
                Nothing is deleted. The images, AI results, report and activity stay, and you can restore the study from
                its page.
              </Text>
              {err && <Banner status="error" title="Not removed" description={err} />}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider>
            <HStack gap={2} hAlign="end">
              <Button label="Cancel" variant="secondary" onClick={() => onOpenChange(false)} isDisabled={busy} />
              <Button label="Remove from worklist" variant="primary" onClick={remove} isLoading={busy}
                isDisabled={busy || !reason} />
            </HStack>
          </LayoutFooter>
        } />
    </Dialog>
  );
}

const DUE = [
  { value: "1", label: "Within 1 day" }, { value: "7", label: "Within 1 week" }, { value: "28", label: "In 4 weeks" },
  { value: "90", label: "In 3 months" }, { value: "180", label: "In 6 months" }, { value: "365", label: "In 12 months" },
];
const URGENCY_DUE: Record<string, string> = { urgent: "1", soon: "7", routine: "90" };

export function FollowUpDialog({ isOpen, onOpenChange, onAdded }: {
  isOpen: boolean; onOpenChange: (o: boolean) => void; onAdded: () => void;
}) {
  const rv = useReview();
  const showToast = useToast();
  const [title, setTitle] = useState("");
  const [urgency, setUrgency] = useState("routine");
  const [due, setDue] = useState("90");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  if (!rv) return null;

  async function save() {
    setBusy(true); setErr("");
    try {
      await api.recommendFollowup({ study_id: rv!.study.id, title: title.trim(), reason: reason.trim(), urgency, due_days: Number(due) });
      showToast({ body: "Follow-up added to Track", uniqueID: `fu-${rv!.study.id}` });
      setTitle(""); setReason("");
      onAdded();
      onOpenChange(false);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog isOpen={isOpen} onOpenChange={onOpenChange} purpose="form">
      <Layout height="auto"
        header={<DialogHeader title="Recommend a follow-up" onOpenChange={onOpenChange} />}
        content={
          <LayoutContent>
            <VStack gap={4}>
              <TextInput label="What should happen next" value={title} onChange={setTitle} isRequired hasAutoFocus
                placeholder="For example: CT chest in 3 months, or sputum Xpert test" />
              <SegmentedControl label="Urgency" value={urgency} size="sm"
                onChange={(u) => { setUrgency(u); setDue(URGENCY_DUE[u] ?? due); }}>
                <SegmentedControlItem label="Urgent" value="urgent" />
                <SegmentedControlItem label="Soon" value="soon" />
                <SegmentedControlItem label="Routine" value="routine" />
              </SegmentedControl>
              <Selector label="Due" options={DUE} value={due} onChange={(v) => setDue(v ?? "90")} />
              <TextArea label="Reason" isOptional rows={3} value={reason} onChange={setReason}
                placeholder="For example: 7 mm solid nodule, right upper lobe (Fleischner)" />
              <Text type="supporting" color="secondary">It goes to Track as in progress, owned by you.</Text>
              {err && <Banner status="error" title="Not added" description={err} />}
            </VStack>
          </LayoutContent>
        }
        footer={
          <LayoutFooter hasDivider>
            <HStack gap={2} hAlign="end">
              <Button label="Cancel" variant="secondary" onClick={() => onOpenChange(false)} isDisabled={busy} />
              <Button label="Add follow-up" variant="primary" onClick={save} isLoading={busy} isDisabled={busy || !title.trim()} />
            </HStack>
          </LayoutFooter>
        } />
    </Dialog>
  );
}

const FOLLOW_UP: Record<string, "blue" | "green" | "gray" | "orange"> = { suggested: "orange", open: "blue", done: "green", dismissed: "gray" };
const FOLLOW_UP_LABEL: Record<string, string> = { suggested: "To accept", open: "In progress", done: "Done", dismissed: "Dismissed" };

/** This study's follow-ups (suggested by the engine or recommended by a reader), with a way to add one. */
export function StudyFollowUps() {
  const rv = useReview();
  const [fus, setFus] = useState<FollowUp[] | null>(null);
  const id = rv?.study.id;
  const version = rv?.followups;
  useEffect(() => {
    if (!id) return;
    let live = true;
    api.followups().then((all) => live && setFus(all.filter((f) => f.study_id === id))).catch(() => live && setFus([]));
    return () => { live = false; };
  }, [id, version]);
  if (!rv) return null;
  return (
    <Section title="Follow-ups" aside={<Button size="sm" variant="ghost" label="Recommend follow-up" onClick={rv.openFollowUp} />}>
      {fus && fus.length === 0 && <Text type="body" color="secondary">None yet.</Text>}
      {fus && fus.length > 0 && (
        <List density="compact" hasDividers>
          {fus.map((f) => (
            <ListItem key={f.id} href="/track" label={f.title}
              description={[f.kind === "radiologist" ? `Recommended by ${f.owner}` : f.source?.rule, f.reason].filter(Boolean).join(" · ")}
              endContent={<Token size="sm" color={FOLLOW_UP[f.status] || "gray"} label={FOLLOW_UP_LABEL[f.status] || f.status} />} />
          ))}
        </List>
      )}
    </Section>
  );
}

/** Other studies of the same patient, newest study date first, each one a click from side-by-side comparison. */
export function Priors() {
  const rv = useReview();
  const priors = rv?.study.priors || [];
  if (!rv || !priors.length) return null;
  return (
    <Section title="Other studies of this patient" aside={`${priors.length}`}>
      <List density="compact" hasDividers>
        {priors.map((p) => (
          <ListItem key={p.id} label={p.label}
            description={[exam(p), p.study_date || new Date(p.created_at).toLocaleDateString(), p.report_status === "reviewed" ? "signed" : "not signed"].join(" · ")}
            startContent={<Thumbnail src={thumb(p.id, 128)} alt={`${exam(p)} image`} label={p.label} />}
            endContent={
              <HStack gap={1}>
                {rv.canCompare && <ToggleButton size="sm" label={`Compare with ${p.label}`} icon={<Columns2 size={14} aria-hidden />}
                  isPressed={rv.compare === p.id} onPressedChange={(on) => rv.setCompare(on ? p.id : null)}
                  tooltip="Show side by side (C)">Compare</ToggleButton>}
                <Button size="sm" variant="ghost" label="Open" href={`/studies/${p.id}`} />
              </HStack>
            } />
        ))}
      </List>
    </Section>
  );
}

const KEYS: { group: string; rows: [string, string][] }[] = [
  { group: "Worklist", rows: [["j", "Next study (or ↓)"], ["k", "Previous study (or ↑)"], ["enter", "Open the selected study"]] },
  {
    group: "Study", rows: [
      ["j", "Next study in reading order"], ["k", "Previous study"], ["h", "Evidence map on or off"], ["r", "Regions on or off"],
      ["up", "Next CT slice, towards the head"], ["down", "Previous CT slice, towards the feet"], ["i", "Invert"], ["plus", "Zoom in"], ["-", "Zoom out"], ["0", "Reset the view"], ["c", "Compare with the patient's most recent other study"],
      ["shift+/", "These shortcuts"],
    ],
  },
];

export function ShortcutsDialog({ isOpen, onOpenChange }: { isOpen: boolean; onOpenChange: (o: boolean) => void }) {
  return (
    <Dialog isOpen={isOpen} onOpenChange={onOpenChange}>
      <Layout height="auto"
        header={<DialogHeader title="Keyboard shortcuts" onOpenChange={onOpenChange} />}
        content={
          <LayoutContent>
            <VStack gap={4}>
              {KEYS.map((g) => (
                <Section key={g.group} title={g.group}>
                  <List density="compact" hasDividers>
                    {g.rows.map(([k, what]) => <ListItem key={k + what} label={what} endContent={<Kbd keys={k} />} />)}
                  </List>
                </Section>
              ))}
            </VStack>
          </LayoutContent>
        } />
    </Dialog>
  );
}
