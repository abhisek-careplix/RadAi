import type { ReactNode } from "react";

export function Priority({ triage, status }: { triage?: { priority: string } | null; status: string }) {
  if (status === "queued" || status === "running")
    return (
      <span className="pill bg-accent-soft text-accent">
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" /> Analyzing
      </span>
    );
  if (status === "failed") return <span className="pill bg-red-soft text-red">Failed</span>;
  if (!triage) return <span className="pill bg-line text-ink-2">New</span>;
  if (triage.priority === "review first")
    return (
      <span className="pill bg-red-soft text-red">
        <span className="h-1.5 w-1.5 rounded-full bg-red" /> Review first
      </span>
    );
  if (triage.priority === "check image") return <span className="pill bg-orange-soft text-orange">Check image</span>;
  return <span className="pill bg-green-soft text-green">Routine</span>;
}

export function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="mt-6 first:mt-0">
      <div className="mb-2.5 flex items-baseline justify-between">
        <h3 className="text-[13px] font-semibold uppercase tracking-wide text-ink-3">{title}</h3>
        {aside && <span className="text-xs text-ink-3">{aside}</span>}
      </div>
      {children}
    </section>
  );
}

export function Bar({ name, value, note, strong }: { name: string; value: number; note?: string; strong?: boolean }) {
  const v = Math.max(0, Math.min(1, value));
  return (
    <div className="py-2">
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <span className={strong ? "font-semibold" : ""}>{name}</span>
        <span className={`tabular-nums ${strong ? "font-semibold text-red" : "text-ink-2"}`}>{v.toFixed(2)}</span>
      </div>
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-line">
        <div className={`h-full rounded-full ${strong ? "bg-red" : "bg-accent"}`} style={{ width: `${v * 100}%` }} />
      </div>
      {note && <div className="mt-1 text-xs text-ink-3">{note}</div>}
    </div>
  );
}

export function EngineBadge({ state }: { state: string }) {
  const map: Record<string, string> = {
    completed: "bg-green-soft text-green",
    failed: "bg-red-soft text-red",
    disabled: "bg-line text-ink-3",
    skipped: "bg-orange-soft text-orange",
  };
  return <span className={`pill ${map[state] || "bg-line text-ink-2"}`}>{state}</span>;
}
