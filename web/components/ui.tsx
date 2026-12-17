"use client";

// Small shared pieces built from Astryx: the priority token, a titled section, a score bar and an engine state.
import type { ReactNode } from "react";
import { Button } from "@astryxdesign/core/Button";
import { HStack, StackItem, VStack } from "@astryxdesign/core/Layout";
import { ProgressBar } from "@astryxdesign/core/ProgressBar";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Heading, Text } from "@astryxdesign/core/Text";
import { Token } from "@astryxdesign/core/Token";
import { useAudience } from "@/lib/me";

type Dot = "success" | "warning" | "error" | "accent" | "neutral";

/** A page that is model information (Accuracy, Model registry): the CarePlix team sees it; a customer is pointed to
 * "About the AI" instead. Nothing renders until the audience is known. */
export function TeamOnlyPage({ children }: { children: ReactNode }) {
  const view = useAudience();
  if (!view) return null;
  if (view.audience === "internal") return <>{children}</>;
  return (
    <VStack gap={4} style={{ padding: "var(--spacing-10) var(--spacing-6)" }}>
      <Heading level={2}>This page is for the CarePlix team</Heading>
      <Text type="body" color="secondary">What each part of the AI does, and how well it performed, is on About the AI.</Text>
      <HStack><Button label="About the AI" variant="primary" href="/about" /></HStack>
    </VStack>
  );
}

/** Model information (model names, versions, gates, operating points, research outputs) for the CarePlix team only.
 * Renders nothing for a customer, and nothing until the audience is known. */
export function InternalOnly({ children }: { children: ReactNode }) {
  const view = useAudience();
  return view?.audience === "internal" ? <>{children}</> : null;
}

/** Suggested priority as a dot and a word: colour is never the only signal. */
export function Priority({ triage, status }: { triage?: { priority: string } | null; status: string }) {
  let dot: Dot = "success";
  let label = "Routine";
  if (status === "queued" || status === "running") { dot = "accent"; label = "Analysing"; }
  else if (status === "failed") { dot = "error"; label = "Analysis failed"; }
  else if (!triage) { dot = "neutral"; label = "New"; }
  else if (triage.priority === "review first") { dot = "error"; label = "Review first"; }
  else if (triage.priority === "check image") { dot = "warning"; label = "Check image"; }
  else if (triage.priority === "manual read") { dot = "warning"; label = "Read manually"; }
  return (
    <HStack gap={1.5} vAlign="center">
      <StatusDot variant={dot} label={label} isPulsing={dot === "accent"} />
      <Text type="label">{label}</Text>
    </HStack>
  );
}

/** A titled block inside a panel; stack several with a VStack gap. */
export function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <VStack gap={2}>
      <HStack gap={2} vAlign="center" wrap="wrap">
        <StackItem size="fill"><Heading level={3}>{title}</Heading></StackItem>
        {typeof aside === "string" ? <Text type="supporting" color="secondary">{aside}</Text> : aside}
      </HStack>
      {children}
    </VStack>
  );
}

/** A 0–1 score with its threshold drawn on the track. */
export function Bar({ name, value, note, strong, threshold }: {
  name: string; value: number; note?: string; strong?: boolean; threshold?: number;
}) {
  const v = Math.max(0, Math.min(1, value));
  return (
    <VStack gap={1}>
      <HStack gap={3} vAlign="center">
        <StackItem size="fill"><Text type={strong ? "label" : "body"}>{name}</Text></StackItem>
        <Text type="label" color={strong ? "primary" : "secondary"}>{v.toFixed(2)}</Text>
      </HStack>
      <ProgressBar label={name} isLabelHidden value={v * 100} max={100} variant={strong ? "error" : "neutral"}
        marks={threshold != null ? [{ value: threshold * 100, label: `alert level ${threshold.toFixed(2)}` }] : undefined} />
      {note && <Text type="supporting" color="secondary">{note}</Text>}
    </VStack>
  );
}

const ENGINE: Record<string, "green" | "red" | "gray" | "orange"> = {
  completed: "green", failed: "red", disabled: "gray", skipped: "orange",
};

export function EngineBadge({ state }: { state: string }) {
  return <Token size="sm" color={ENGINE[state] || "default"} label={state} />;
}

/** Gate status of a model output: cleared for decision support, or research only. */
export function GateToken({ validated }: { validated?: boolean }) {
  return <Token size="sm" color={validated ? "green" : "gray"} label={validated ? "Gate-cleared" : "Research only"} />;
}
