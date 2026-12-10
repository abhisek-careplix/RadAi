"use client";

/**
 * Follow-up lanes (Astryx `kanban-board`): one lane per status, cards sorted so overdue and urgent work sits on top.
 * A card moves by dragging it to another lane (a long press lifts it on touch) or, from the keyboard, with its
 * buttons and its "Move to" menu. The board only reports the move; the page decides what it means and saves it.
 * While community screening is parked (Phase 2) the board shows only follow-ups tied to a study.
 */
import { useEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent } from "react";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { EmptyState } from "@astryxdesign/core/EmptyState";
import { Icon } from "@astryxdesign/core/Icon";
import { InfoTip } from "@astryxdesign/core/InfoTip";
import { HStack, Layout, LayoutContent, LayoutHeader, StackItem, VStack } from "@astryxdesign/core/Layout";
import { Link } from "@astryxdesign/core/Link";
import { MoreMenu } from "@astryxdesign/core/MoreMenu";
import { Skeleton } from "@astryxdesign/core/Skeleton";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Timestamp } from "@astryxdesign/core/Timestamp";
import { useLongPress } from "@astryxdesign/core/hooks";
import { Ban, CircleCheck, CircleDashed, Inbox } from "lucide-react";
import type { FollowUp } from "@/lib/api";
import { SCREENING } from "@/lib/features";

export type Status = FollowUp["status"];
type Dot = "success" | "warning" | "error" | "accent" | "neutral";

export type Lane = {
  status: Status;
  title: string;
  dot: Dot;
  tip: string;
  emptyTitle: string;
  emptyHint: string;
  icon: typeof Inbox;
};

export const LANES: Lane[] = [
  {
    status: "suggested", title: "To accept", dot: "neutral", icon: Inbox,
    tip: "Suggested by a published rule. Nothing happens until a named person accepts it.",
    emptyTitle: "Nothing to accept", emptyHint: "New follow-ups suggested by the rules appear here.",
  },
  {
    status: "open", title: "In progress", dot: "accent", icon: CircleDashed,
    tip: "Accepted by a named person and not yet completed.",
    emptyTitle: "Nothing in progress", emptyHint: "Accept a follow-up, or drag it here, to start it.",
  },
  {
    status: "done", title: "Done", dot: "success", icon: CircleCheck,
    tip: "Completed, with the result recorded against the person who completed it.",
    emptyTitle: "Nothing completed yet", emptyHint: "Complete a follow-up to record its result here.",
  },
  {
    status: "dismissed", title: "Dismissed", dot: "neutral", icon: Ban,
    tip: "Judged not needed by a named person. Move a card back to reopen it.",
    emptyTitle: "Nothing dismissed", emptyHint: "Dismissed follow-ups appear here.",
  },
];

export const URGENCY: Record<string, { label: string; dot: Dot; rank: number }> = {
  urgent: { label: "Urgent", dot: "error", rank: 0 },
  soon: { label: "Soon", dot: "warning", rank: 1 },
  routine: { label: "Routine", dot: "neutral", rank: 2 },
};

/** Overdue first, then urgent, soon, routine, then the earliest due date. */
export function byPriority(a: FollowUp, b: FollowUp): number {
  return Number(b.overdue) - Number(a.overdue)
    || (URGENCY[a.urgency]?.rank ?? 3) - (URGENCY[b.urgency]?.rank ?? 3)
    || (a.due_at ?? "~").localeCompare(b.due_at ?? "~");
}

const OWNER_LABEL: Record<Status, string> = {
  suggested: "Last moved by", open: "Accepted by", done: "Completed by", dismissed: "Dismissed by",
};

/** A radiologist's own recommendation, rather than one suggested by a published rule. */
const isRecommendation = (f: FollowUp) => f.kind === "radiologist" || f.source?.rule === "radiologist recommendation";
/** Who recommended it: kept on the source, since the owner changes as people move the card. */
const recommender = (f: FollowUp) => String(f.source?.by || f.owner || "a radiologist");

// Pointer travel before a press becomes a drag, so clicks on the card's controls still register.
const DRAG_THRESHOLD = 5;
const LANE_MIN_WIDTH = 280;

const styles: Record<string, CSSProperties> = {
  wideLane: { flexBasis: 0, minWidth: LANE_MIN_WIDTH, height: "100%" },
  card: { cursor: "grab", userSelect: "none", touchAction: "manipulation" },
  cardLocked: { userSelect: "none", touchAction: "manipulation" },
  carried: { display: "none" },
};

const ghostStyle = (height: number): CSSProperties => ({
  height,
  borderRadius: "var(--radius-container)",
  border: "var(--border-width, 1px) dashed var(--color-border-emphasized)",
  backgroundColor: "var(--color-background-card)",
});

const floatingStyle = (x: number, y: number, width: number): CSSProperties => ({
  position: "fixed",
  insetBlockStart: 0,
  insetInlineStart: 0,
  width,
  transform: `translate(${x}px, ${y}px)`,
  pointerEvents: "none",
  cursor: "grabbing",
  zIndex: 1000,
});

interface DragState {
  id: string;
  width: number;
  height: number;
  offsetX: number;
  offsetY: number;
  x: number;
  y: number;
  target: Status | null;
}

/** The lane under a viewport point. The floating card ignores the pointer, so this reads the lane beneath it. */
function laneAt(x: number, y: number): Status | null {
  const el = document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-lane]");
  return (el?.dataset.lane as Status | undefined) ?? null;
}

function Urgency({ f }: { f: FollowUp }) {
  const u = URGENCY[f.urgency] ?? URGENCY.routine;
  return (
    <HStack gap={1} vAlign="center">
      <StatusDot variant={u.dot} label={`${u.label} urgency`} />
      <Text type="supporting" weight={f.urgency === "urgent" ? "semibold" : undefined}>{u.label}</Text>
    </HStack>
  );
}

function Overdue() {
  return (
    <HStack gap={1} vAlign="center">
      <StatusDot variant="error" label="Overdue" />
      <Text type="supporting" weight="semibold">Overdue</Text>
    </HStack>
  );
}

function FollowUpBody({ f, canAct, lanes, onMove }: {
  f: FollowUp; canAct: boolean; lanes: Lane[]; onMove: (f: FollowUp, to: Status) => void;
}) {
  const locked = canAct ? undefined : "Enter your name first: every action is recorded against a named person";
  const active = f.status === "suggested" || f.status === "open";
  const isRecommended = isRecommendation(f);
  const screeningId = SCREENING ? f.screening_id : null;
  // a recommendation starts open under the person who made it: "Accepted by" would only repeat them
  const isOwnerShown = !!f.owner && !(isRecommended && f.status === "open" && f.owner === recommender(f));
  return (
    <VStack gap={2}>
      <HStack hAlign="between" vAlign="start" gap={2}>
        <HStack gap={3} vAlign="center" wrap="wrap">
          <Urgency f={f} />
          {f.overdue && <Overdue />}
        </HStack>
        <MoreMenu
          label={`Actions for ${f.title}`}
          size="sm"
          alignment="end"
          isDisabled={!canAct}
          items={lanes.filter((l) => l.status !== f.status).map((l) => ({
            label: `Move to ${l.title}`,
            onClick: () => onMove(f, l.status),
          }))}
        />
      </HStack>

      <VStack gap={1}>
        <Heading level={4} accessibilityLevel={3}>{f.title}</Heading>
        <Text type="supporting" color="secondary">{f.reason}</Text>
      </VStack>

      {f.result && <Text type="body">Result: {f.result}</Text>}

      <VStack gap={0.5}>
        {isRecommended ? (
          <Text type="supporting" color="secondary">Recommended by {recommender(f)}</Text>
        ) : f.source?.rule && <Text type="supporting" color="secondary">Rule: {String(f.source.rule)}</Text>}
        {f.due_at && (
          <Text type="supporting" color="secondary">
            Due <Timestamp value={f.due_at} format="date" type="inherit" color="inherit" />
          </Text>
        )}
        {isOwnerShown && <Text type="supporting" color="secondary">{OWNER_LABEL[f.status]} {f.owner}</Text>}
        <Text type="supporting" color="secondary">
          {isRecommended ? "Recommended" : "Suggested"}{" "}
          <Timestamp value={f.created_at} format="relative" type="inherit" color="inherit" />
        </Text>
      </VStack>

      {(f.study_id || screeningId || active) && (
        <HStack gap={3} vAlign="center" wrap="wrap">
          {f.study_id && <Link href={`/studies/${f.study_id}`} type="supporting">Study</Link>}
          {screeningId && <Link href={`/screenings/${screeningId}`} type="supporting">Screening</Link>}
          {active && (
            <>
              <StackItem size="fill" />
              <Button label="Dismiss" variant="ghost" size="sm" isDisabled={!canAct} tooltip={locked}
                onClick={() => onMove(f, "dismissed")} />
              {f.status === "suggested" ? (
                <Button label="Accept" variant="primary" size="sm" isDisabled={!canAct} tooltip={locked}
                  onClick={() => onMove(f, "open")} />
              ) : (
                <Button label="Complete" variant="primary" size="sm" isDisabled={!canAct} tooltip={locked}
                  onClick={() => onMove(f, "done")} />
              )}
            </>
          )}
        </HStack>
      )}
    </VStack>
  );
}

function LaneColumn({ lane, count, isWide, isLoading, children }: {
  lane: Lane; count: number; isWide: boolean; isLoading: boolean; children: React.ReactNode;
}) {
  return (
    <Card variant="muted" padding={0} height={isWide ? "100%" : undefined} data-lane={lane.status}>
      <Layout
        height={isWide ? "fill" : "auto"}
        header={
          <LayoutHeader hasDivider padding={3}>
            <HStack hAlign="between" vAlign="center" gap={2}>
              <HStack gap={2} vAlign="center">
                <StatusDot variant={lane.dot} label={`${lane.title} lane`} />
                <Heading level={4} accessibilityLevel={2}>{lane.title}</Heading>
                <InfoTip content={lane.tip} label={`About ${lane.title}`} />
              </HStack>
              <Text type="supporting" color="secondary" hasTabularNumbers>{isLoading ? "–" : count}</Text>
            </HStack>
          </LayoutHeader>
        }
        content={
          <LayoutContent padding={2} isScrollable={isWide}>
            {isLoading ? (
              <VStack gap={2}>
                {[0, 1].map((i) => <Skeleton key={i} height={148} index={i} />)}
              </VStack>
            ) : children ?? (
              <EmptyState isCompact title={lane.emptyTitle} description={lane.emptyHint}
                icon={<Icon icon={lane.icon} size="lg" color="secondary" />} />
            )}
          </LayoutContent>
        }
      />
    </Card>
  );
}

export function TrackBoard({ rows: allRows, lanes, isWide, canAct, onMove, onBlocked }: {
  rows: FollowUp[] | null;
  lanes: Lane[];
  /** lanes side by side (each scrolls on its own) or stacked */
  isWide: boolean;
  canAct: boolean;
  onMove: (f: FollowUp, to: Status) => void;
  onBlocked: () => void;
}) {
  const [drag, setDrag] = useState<DragState | null>(null);
  const boardRef = useRef<HTMLElement>(null);
  const teardownRef = useRef<(() => void) | null>(null);
  // While a finger carries a card its touch moves must not scroll the board.
  const carryingRef = useRef(false);
  // A finger lifts a card with a long press, so a swipe that starts on a card still scrolls.
  const liftRef = useRef<(() => void) | null>(null);
  const longPress = useLongPress({ onLongPress: () => liftRef.current?.() });
  // follow-ups with no study came from a screening alone, which is parked for Phase 2
  const rows = SCREENING || !allRows ? allRows : allRows.filter((f) => f.study_id);

  // One non-passive listener on the board, registered before any touch starts, so a carried card's moves can be held.
  useEffect(() => {
    const el = boardRef.current;
    if (!el) return;
    const hold = (ev: TouchEvent) => { if (carryingRef.current) ev.preventDefault(); };
    el.addEventListener("touchmove", hold, { passive: false });
    return () => el.removeEventListener("touchmove", hold);
  }, [isWide]);

  const isDragging = drag !== null;
  useEffect(() => {
    if (!isDragging) return;
    const previous = document.body.style.userSelect;
    document.body.style.userSelect = "none";
    return () => { document.body.style.userSelect = previous; };
  }, [isDragging]);
  useEffect(() => () => teardownRef.current?.(), []);

  const byLane = new Map<Status, FollowUp[]>(lanes.map((l) => [l.status, []]));
  for (const f of rows ?? []) byLane.get(f.status)?.push(f);
  for (const list of byLane.values()) list.sort(byPriority);

  function onCardPointerDown(e: ReactPointerEvent<HTMLDivElement>, f: FollowUp) {
    if (e.button !== 0) return;
    // the card's own controls (buttons, links, its menu) handle their own presses
    if ((e.target as HTMLElement).closest("button, a, input, textarea, [role='menuitem'], [role='menu']")) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const startX = e.clientX;
    const startY = e.clientY;
    const offsetX = startX - rect.left;
    const offsetY = startY - rect.top;
    const byTouch = e.pointerType === "touch";
    let started = false;
    let target: Status | null = null;

    const follow = (x: number, y: number) => {
      started = true;
      carryingRef.current = e.pointerType !== "mouse";
      target = laneAt(x, y);
      setDrag({ id: f.id, width: rect.width, height: rect.height, offsetX, offsetY, x, y, target });
    };

    if (byTouch) {
      liftRef.current = () => follow(startX, startY);
      longPress.start({ x: startX, y: startY });
    }

    const onPointerMove = (ev: PointerEvent) => {
      if (!started && byTouch) {
        // the finger moved before the long press: it is a scroll
        if (!longPress.moveTo({ x: ev.clientX, y: ev.clientY })) teardownRef.current?.();
        return;
      }
      if (!started && Math.abs(ev.clientX - startX) + Math.abs(ev.clientY - startY) < DRAG_THRESHOLD) return;
      follow(ev.clientX, ev.clientY);
    };
    const onCancel = () => {
      teardownRef.current?.();
      setDrag(null);
    };
    const onUp = () => {
      teardownRef.current?.();
      setDrag(null);
      if (!started || !target || target === f.status) return;
      if (canAct) onMove(f, target);
      else onBlocked();
    };
    const teardown = () => {
      longPress.cancel();
      liftRef.current = null;
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      carryingRef.current = false;
      teardownRef.current = null;
    };
    teardownRef.current = teardown;
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
  }

  const dragged = drag ? rows?.find((f) => f.id === drag.id) : undefined;

  function laneCards(status: Status) {
    const list = byLane.get(status) ?? [];
    const visible = drag ? list.filter((f) => f.id !== drag.id) : list;
    const carried = drag ? list.find((f) => f.id === drag.id) : undefined;
    const isTarget = Boolean(drag && dragged && drag.target === status);
    if (!visible.length && !carried && !isTarget) return null;

    const nodes = visible.map((f) => (
      <Card key={f.id} padding={3} style={canAct ? styles.card : styles.cardLocked}
        onPointerDown={(e) => onCardPointerDown(e, f)}>
        <FollowUpBody f={f} canAct={canAct} lanes={lanes} onMove={onMove} />
      </Card>
    ));
    if (isTarget && drag && dragged) {
      // the slot the card will take once it lands, in this lane's priority order
      const at = [...visible, dragged].sort(byPriority).indexOf(dragged);
      nodes.splice(at, 0, <VStack key="drop-slot" style={ghostStyle(drag.height)} aria-hidden />);
    }
    // the carried card stays mounted (hidden): a touch's moves go to the element it started on
    if (carried) {
      nodes.push(
        <Card key={carried.id} padding={3} style={styles.carried} onPointerDown={(e) => onCardPointerDown(e, carried)}>
          <FollowUpBody f={carried} canAct={canAct} lanes={lanes} onMove={onMove} />
        </Card>,
      );
    }
    return <VStack gap={2}>{nodes}</VStack>;
  }

  const columns = lanes.map((lane) => (
    <LaneColumn key={lane.status} lane={lane} count={byLane.get(lane.status)?.length ?? 0} isWide={isWide}
      isLoading={rows === null}>
      {laneCards(lane.status)}
    </LaneColumn>
  ));

  return (
    <>
      {isWide ? (
        <HStack ref={boardRef} gap={4} padding={4} height="100%" isScrollable>
          {columns.map((c) => <StackItem key={c.key} size="fill" style={styles.wideLane}>{c}</StackItem>)}
        </HStack>
      ) : (
        <VStack ref={boardRef} gap={4} padding={4}>{columns}</VStack>
      )}
      {drag && dragged && (
        <Card padding={3} elevation="high" style={floatingStyle(drag.x - drag.offsetX, drag.y - drag.offsetY, drag.width)}>
          <FollowUpBody f={dragged} canAct={canAct} lanes={lanes} onMove={() => {}} />
        </Card>
      )}
    </>
  );
}
