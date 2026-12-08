"use client";

import type { Screening } from "@/lib/api";

export function CoughSummary({ s }: { s: Screening }) {
  const c = s.cough;
  if (!c) return <p className="mt-3 text-sm text-ink-3">No cough recording.</p>;
  const p = c.primary ? c.models[c.primary] : null;
  return (
    <div className="mt-3 rounded-2xl bg-bg p-4 text-sm">
      <div className="flex items-baseline justify-between">
        <span className="font-semibold">Cough analysis</span>
        <span className="text-xs text-ink-3">Google HeAR · CarePlix cough head</span>
      </div>
      <div className="mt-1 text-ink-2">
        {c.quality.coughs} coughs heard{c.quality.ok ? "" : " · recording quality low"}
      </div>
      {p && typeof p.score === "number" ? (
        <div className="mt-2">
          <div className="flex justify-between"><span>{p.name}</span><span className="tabular-nums font-semibold">{p.score.toFixed(2)}</span></div>
          <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-line"><div className="h-full rounded-full bg-accent" style={{ width: `${p.score * 100}%` }} /></div>
          <div className="mt-1 text-xs text-ink-3">
            {c.counts_in_decision ? "Validated: can add people to the X-ray list" : "Research only: not used in the suggestion"}
          </div>
        </div>
      ) : (
        <div className="mt-1 text-xs text-ink-3">{c.embedding?.detail || c.gate_reasons?.[0] || "No trained cough model yet"}</div>
      )}
    </div>
  );
}
