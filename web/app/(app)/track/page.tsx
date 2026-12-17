"use client";

/**
 * Follow-ups (Astryx `kanban-board`): lanes To accept, In progress and Done, with Dismissed behind a switch.
 * Moving a card between lanes is the action: accept, complete (with a result), dismiss or reopen, each recorded
 * against the signed-in account, or against a typed name when nobody is signed in.
 */
import { useCallback, useEffect, useState } from "react";
import { Banner } from "@astryxdesign/core/Banner";
import { Button } from "@astryxdesign/core/Button";
import { Dialog, DialogHeader } from "@astryxdesign/core/Dialog";
import { HStack, Layout, LayoutContent, LayoutFooter, LayoutHeader, StackItem, VStack } from "@astryxdesign/core/Layout";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Switch } from "@astryxdesign/core/Switch";
import { Heading, Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { useToast } from "@astryxdesign/core/Toast";
import { useMediaQuery } from "@astryxdesign/core/hooks";
import { LANES, TrackBoard, type Status } from "@/components/track-board";
import { api, type FollowUp } from "@/lib/api";
import { useMe } from "@/lib/me";

const OWNER_KEY = "careplix.track.owner";

function Stat({ value, label, isAlert = false }: { value: number | null; label: string; isAlert?: boolean }) {
  return (
    <HStack gap={1} vAlign="center">
      {isAlert && !!value && <StatusDot variant="error" label={label} />}
      <Text type="body" weight="semibold" hasTabularNumbers>{value ?? "–"}</Text>
      <Text type="body" color="secondary">{label}</Text>
    </HStack>
  );
}

function verb(from: Status, to: Status): string {
  if (to === "open" && from === "suggested") return "Accepted";
  if (to === "done") return "Completed";
  if (to === "dismissed") return "Dismissed";
  return `Moved to ${LANES.find((l) => l.status === to)?.title ?? to}`;
}

export default function Track() {
  const showToast = useToast();
  const me = useMe();
  const [rows, setRows] = useState<FollowUp[] | null>(null);
  const [owner, setOwner] = useState("");
  const [err, setErr] = useState<{ title: string; detail: string } | null>(null);
  const [showDismissed, setShowDismissed] = useState(false);
  // the follow-up being completed; kept while the dialog closes so its title stays through the animation
  const [completing, setCompleting] = useState<FollowUp | null>(null);
  const [isCompleteOpen, setIsCompleteOpen] = useState(false);
  const [result, setResult] = useState("");
  const actor = me.email || owner.trim();
  // wide: lanes side by side, each scrolling on its own; narrow: lanes stacked and the page scrolls
  const isWide = !useMediaQuery("(max-width: 767px)");

  const load = useCallback(
    () => api.followups().then(setRows).catch((e) => setErr({ title: "Could not load follow-ups", detail: e.message })),
    [],
  );
  useEffect(() => {
    load();
    try {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time restore from browser storage
      setOwner(localStorage.getItem(OWNER_KEY) || "");
    } catch {}
  }, [load]);

  function blocked() {
    showToast({ body: "Enter your name first: every action is recorded against a named person.", uniqueID: "track-name" });
  }

  async function save(f: FollowUp, to: Status, res: string) {
    setErr(null);
    try {
      localStorage.setItem(OWNER_KEY, owner);
    } catch {}
    setRows((rs) => rs && rs.map((x) => (x.id === f.id ? { ...x, status: to, result: res } : x)));
    try {
      const updated = await api.updateFollowup(f.id, { status: to, owner: actor, result: res });
      setRows((rs) => rs && rs.map((x) => (x.id === f.id ? updated : x)));
      showToast({ body: `${verb(f.status, to)}: ${f.title}`, uniqueID: `followup-${f.id}` });
      load();
    } catch (e) {
      setRows((rs) => rs && rs.map((x) => (x.id === f.id ? f : x)));
      setErr({ title: `Could not update "${f.title}"`, detail: (e as Error).message });
    }
  }

  /** Every lane change goes through here: completing asks for the result first. */
  function move(f: FollowUp, to: Status) {
    if (to === f.status) return;
    if (!actor) return blocked();
    if (to === "done") {
      setCompleting(f);
      setResult(f.result || "");
      setIsCompleteOpen(true);
      return;
    }
    void save(f, to, f.result || "");
  }

  async function complete() {
    if (!completing) return;
    setIsCompleteOpen(false);
    await save(completing, "done", result.trim());
  }

  const all = rows ?? [];
  const count = (pred: (f: FollowUp) => boolean) => (rows ? all.filter(pred).length : null);
  const active = (f: FollowUp) => f.status === "suggested" || f.status === "open";
  const lanes = LANES.filter((l) => l.status !== "dismissed" || showDismissed);
  const dismissed = all.filter((f) => f.status === "dismissed").length;

  return (
    <>
      <Layout
        height="fill"
        header={
          <LayoutHeader hasDivider>
            <HStack gap={3} vAlign="center" wrap="wrap">
              <StackItem size="fill">
                <Heading level={1}>Follow-ups</Heading>
              </StackItem>
              {me.loaded && (me.email ? (
                <Text type="supporting" color="secondary">
                  Acting as <Text type="inherit" color="primary" weight="medium">{me.email}</Text>
                </Text>
              ) : (
                <TextInput label="Your name" size="sm" width={240} placeholder="Required to act" value={owner}
                  onChange={setOwner} autoComplete="name"
                  labelTooltip="Not signed in: each accept, completion and dismissal is recorded against this name." />
              ))}
            </HStack>
          </LayoutHeader>
        }
        content={
          <LayoutContent role="main" padding={0}>
            <VStack gap={0} height={isWide ? "100%" : undefined} minHeight={0}>
              <VStack gap={3} padding={4} paddingBlockEnd={0}>
                <Text type="body" color="secondary">
                  The next action each result calls for, from published guidelines. Nothing happens until a named person
                  accepts it.
                </Text>
                <HStack gap={5} vAlign="center" wrap="wrap">
                  <Stat value={count(active)} label="open actions" />
                  <Stat value={count((f) => f.urgency === "urgent" && active(f))} label="urgent" isAlert />
                  <Stat value={count((f) => f.overdue)} label="overdue" isAlert />
                  <Stat value={count((f) => f.status === "done")} label="completed" />
                  <StackItem size="fill" />
                  <Switch label={`Show dismissed${rows ? ` (${dismissed})` : ""}`} size="sm" value={showDismissed}
                    onChange={setShowDismissed} />
                </HStack>
              </VStack>
              {err && (
                <VStack padding={4} paddingBlockEnd={0}>
                  <Banner status="error" title={err.title} description={err.detail} isDismissable onDismiss={() => setErr(null)} />
                </VStack>
              )}
              <StackItem size="fill" isScrollable={isWide}>
                <TrackBoard rows={rows} lanes={lanes} isWide={isWide} canAct={!!actor} onMove={move} onBlocked={blocked} />
              </StackItem>
            </VStack>
          </LayoutContent>
        }
      />

      <Dialog isOpen={isCompleteOpen} onOpenChange={setIsCompleteOpen} purpose="form">
        <Layout
          height="auto"
          header={<DialogHeader title="Complete follow-up" subtitle={completing?.title} onOpenChange={setIsCompleteOpen} />}
          content={
            <LayoutContent>
              <TextInput label="Result" placeholder="e.g. Xpert MTB detected" value={result} onChange={setResult}
                hasAutoFocus isOptional
                onKeyDown={(e) => {
                  // stop the Enter from also pressing whatever takes focus once the dialog closes
                  if (e.key === "Enter") { e.preventDefault(); void complete(); }
                }}
                description={`Recorded against ${actor || "your name"} in the audit trail.`} />
            </LayoutContent>
          }
          footer={
            <LayoutFooter hasDivider>
              <HStack gap={2} hAlign="end">
                <Button label="Cancel" variant="secondary" onClick={() => setIsCompleteOpen(false)} />
                <Button label="Complete" variant="primary" onClick={complete} />
              </HStack>
            </LayoutFooter>
          }
        />
      </Dialog>
    </>
  );
}
