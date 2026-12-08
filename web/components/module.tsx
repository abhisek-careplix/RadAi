"use client";

import { useEffect, useState } from "react";
import { Section } from "@/components/ui";
import { api, MODULES, type FollowUp, type Study } from "@/lib/api";

/** Summary for bone X-ray, head CT and chest CT studies: findings with gate status, measurements, follow-ups. */
export function ModuleSummary({ study }: { study: Study }) {
  const r = study.analysis!.result!;
  const findings = r.findings || [];
  const meas = Object.entries(r.measurements || {});
  const [fus, setFus] = useState<FollowUp[]>([]);
  useEffect(() => {
    api.followups().then((all) => setFus(all.filter((f) => f.study_id === study.id))).catch(() => {});
  }, [study.id]);
  const urgent = r.triage.priority === "review first";

  return (
    <div>
      <Section title="Suggested priority" aside={`${MODULES[r.module || ""] || r.module} · engine ${r.engine_version} · ${r.mode}`}>
        <div className={`rounded-2xl p-4 ${urgent ? "bg-red-soft" : "bg-green-soft"}`}>
          <div className="text-[17px] font-semibold capitalize">{r.triage.priority}</div>
          <ul className="mt-1 space-y-0.5 text-sm text-ink-2">
            {r.triage.reasons.length ? r.triage.reasons.map((x) => <li key={x}>{x}</li>) : <li>No model flagged a finding.</li>}
          </ul>
          <div className="mt-2 text-xs text-ink-3">Decision support only. The reading clinician decides; nothing is acted on automatically.</div>
        </div>
      </Section>

      <Section title="Findings" aside={findings.length ? `${findings.filter((f) => f.flag).length} flagged` : undefined}>
        {findings.length === 0 && <p className="text-sm text-ink-3">No model findings for this study.</p>}
        <div className="space-y-1">
          {findings.map((f, i) => (
            <div key={`${f.name}-${i}`} className="py-2">
              <div className="flex items-baseline justify-between gap-3 text-sm">
                <span className={f.flag ? "font-semibold" : ""}>
                  {f.name}
                  {f.diameter_mm ? <span className="text-ink-3"> · {f.diameter_mm.toFixed(0)} mm</span> : null}
                  {f.volume_ml ? <span className="text-ink-3"> · {f.volume_ml.toFixed(1)} ml</span> : null}
                  {f.location ? <span className="text-ink-3"> · {f.location}</span> : null}
                </span>
                <span className={`tabular-nums ${f.flag ? "font-semibold text-red" : "text-ink-2"}`}>{f.score.toFixed(2)}</span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-line">
                <div className={`h-full rounded-full ${f.flag ? "bg-red" : "bg-accent"}`} style={{ width: `${Math.min(1, f.score) * 100}%` }} />
              </div>
              <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-ink-3">
                <span>threshold {f.threshold.toFixed(2)}</span>
                <span>{f.model}</span>
                <span className={f.validated ? "text-green" : "text-orange"}>{f.validated ? "gate-cleared" : "research only"}</span>
                {f.detail && <span>{f.detail}</span>}
              </div>
            </div>
          ))}
        </div>
      </Section>

      {meas.length > 0 && (
        <Section title="Measurements">
          <div className="grid grid-cols-2 gap-2">
            {meas.map(([k, m]) => (
              <div key={k} className="rounded-2xl bg-bg p-3">
                <div className="text-xs text-ink-3">{k}</div>
                <div className="mt-0.5 text-[19px] font-semibold tabular-nums">
                  {typeof m.value === "number" ? (Math.abs(m.value) < 1 ? m.value.toFixed(3) : m.value.toFixed(m.value < 10 ? 1 : 0)) : String(m.value)}
                  <span className="ml-1 text-sm font-normal text-ink-3">{m.unit}</span>
                </div>
                {m.model && <div className="text-[11px] text-ink-3">{m.model}</div>}
              </div>
            ))}
          </div>
        </Section>
      )}

      {(r.evidence?.length || 0) > 0 && (
        <Section title="Slices to look at" aside="open in OHIF">
          <ul className="space-y-1 text-sm">
            {r.evidence!.slice(0, 8).map((e, i) => (
              <li key={i} className="flex justify-between"><span>{e.label}</span><span className="tabular-nums text-ink-3">slice {e.slice}</span></li>
            ))}
          </ul>
        </Section>
      )}

      {fus.length > 0 && (
        <Section title="Track" aside="suggested follow-ups">
          <ul className="space-y-2">
            {fus.map((f) => (
              <li key={f.id} className="rounded-2xl bg-bg p-3 text-sm">
                <div className="flex justify-between gap-2"><span className="font-medium">{f.title}</span><span className="pill bg-line text-ink-2">{f.status}</span></div>
                <div className="text-xs text-ink-3">{f.reason} · {f.source?.rule}</div>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {(r.notes?.length || 0) > 0 && (
        <Section title="Notes"><ul className="space-y-1 text-sm text-ink-2">{r.notes!.map((n) => <li key={n}>{n}</li>)}</ul></Section>
      )}
      {r.unsupported?.length > 0 && (
        <Section title="Draft report check">
          <ul className="space-y-1 text-sm text-orange">
            {r.unsupported.map((u, i) => <li key={i}>“{u.sentence}” — {u.concept}</li>)}
          </ul>
        </Section>
      )}
    </div>
  );
}
