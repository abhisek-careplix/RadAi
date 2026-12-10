// How a study reads in the worklist: its group, its status dot, and the one line that says why.
import type { Study } from "@/lib/api";

export type Group = "first" | "analysing" | "attention" | "routine" | "signed";

export const GROUPS: { key: Group; label: string; hint: string }[] = [
  { key: "first", label: "Review first", hint: "AI raised the priority" },
  { key: "analysing", label: "Analysing", hint: "AI is reading these now" },
  { key: "attention", label: "Needs attention", hint: "AI could not give a result" },
  { key: "routine", label: "Routine", hint: "No AI flag" },
  { key: "signed", label: "Signed", hint: "Report signed by a clinician" },
];

export const EXAM: Record<string, string> = {
  chest_xray: "Chest X-ray", msk_xray: "Bone X-ray", head_ct: "Head CT", chest_ct: "Chest CT",
};

export function exam(s: Study): string {
  return EXAM[s.module || "chest_xray"] || s.module || "Study";
}

export function group(s: Study): Group {
  if (s.status === "queued" || s.status === "running") return "analysing";
  if (s.report_status === "reviewed") return "signed";
  const p = s.triage?.priority;
  if (s.status === "failed" || p === "check image" || p === "manual read" || needsSeries(s) || noResult(s)) {
    return "attention";
  }
  return p === "review first" ? "first" : "routine";
}

/** A lone CT slice or a few key images: the CT models need the whole series. */
export function needsSeries(s: Study): boolean {
  return (s.triage?.reasons || []).some((r) => /upload the whole series/i.test(r));
}

function noResult(s: Study): boolean {
  return (s.triage?.reasons || []).some((r) => /did not return a result|not connected|read manually/i.test(r));
}

export const DOT: Record<Group, "error" | "accent" | "warning" | "neutral" | "success"> = {
  first: "error", analysing: "accent", attention: "warning", routine: "neutral", signed: "success",
};

/** The first reason, without the operating-point details that make rows unreadable. */
export function reason(s: Study): string {
  if (s.status === "queued" || s.status === "running") return "AI is reading this study";
  if (s.status === "failed") return "Analysis failed: open the study to re-run it";
  return clean(s.triage?.reasons?.[0] || "") || "No AI flag";
}

/** "X flagged (0.95 ≥ 0.57) (long model detail…)" → "X flagged (0.95 ≥ 0.57)". */
export function clean(r: string): string {
  const scored = r.match(/^(.+?\(\d[\d.]* ≥ \d[\d.]*\))/);
  return (scored ? scored[1] : r).replace(/\s+/g, " ").trim();
}

export function thumb(id: string, size = 128): string {
  return `/api/studies/${id}/thumb?size=${size}`;
}

/** What `clean` drops from a reason: the model and operating-point detail, for a description line. */
export function detail(r: string): string {
  const head = clean(r);
  const rest = r.replace(/\s+/g, " ").trim().slice(head.length).replace(/^[\s·:;,-]+/, "").replace(/^\((.*)\)$/, "$1");
  return rest;
}

/** A gate-cleared model flagged a time-critical finding (a bleed, a pneumothorax): read it before anything else. */
export function critical(s: Study): boolean {
  return !!s.triage?.critical && group(s) === "first";
}

/** The studies of one group in reading order: time-critical first, then as listed (newest first). */
export function inGroup(studies: Study[], key: Group): Study[] {
  return studies.filter((s) => group(s) === key).sort((a, b) => Number(critical(b)) - Number(critical(a)));
}

/** Reading order across the worklist groups: the order "Next study" follows. */
export function readingOrder(studies: Study[]): Study[] {
  return GROUPS.flatMap((g) => inGroup(studies, g.key));
}

/** Model labels a reader would not recognise, said plainly (the model's own name stays in the data). */
const PLAIN: Record<string, string> = { Object: "Foreign object or device" };
export const findingName = (name: string) => PLAIN[name] || name;
