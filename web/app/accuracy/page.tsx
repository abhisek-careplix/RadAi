"use client";

import { useEffect, useState } from "react";
import { type Json, api, pct } from "@/lib/api";

type Eng = {
  label: string;
  coverage?: string;
  n: number;
  positives: number;
  auc?: number;
  auc_ci?: [number, number];
  spec_at_90_sens?: number;
  roc?: [number, number][];
  at_threshold?: {
    threshold: number; sensitivity: number; specificity: number; ppv: number; npv: number;
    sensitivity_ci: [number, number]; specificity_ci: [number, number]; meets_who_minimal: boolean;
    tp: number; fn: number; tn: number; fp: number;
  };
  calibration?: { brier: number; ece: number };
};

const COLORS = ["#0071e3", "#e30000", "#34c759", "#ff9500", "#af52de", "#5ac8fa", "#8e8e93"];

function Roc({ engines }: { engines: [string, Eng][] }) {
  const S = 300;
  const withRoc = engines.filter(([, e]) => e.roc?.length);
  return (
    <svg viewBox={`-34 -10 ${S + 50} ${S + 46}`} className="w-full max-w-[380px]">
      <rect x={0} y={0} width={S} height={S} fill="none" stroke="var(--line)" />
      {[0.25, 0.5, 0.75].map((g) => (
        <g key={g}>
          <line x1={g * S} y1={0} x2={g * S} y2={S} stroke="var(--line)" />
          <line x1={0} y1={S - g * S} x2={S} y2={S - g * S} stroke="var(--line)" />
        </g>
      ))}
      <line x1={0} y1={S} x2={S} y2={0} stroke="var(--ink-3)" strokeDasharray="4 4" />
      {/* WHO minimal target: sensitivity >= 0.9, specificity >= 0.7 (FPR <= 0.3) */}
      <rect x={0} y={0} width={0.3 * S} height={0.1 * S} fill="rgba(52,199,89,.18)" stroke="#34c759" strokeDasharray="3 3" />
      {withRoc.map(([k, e], i) => (
        <polyline key={k} fill="none" stroke={COLORS[i % COLORS.length]} strokeWidth={2.2}
          points={e.roc!.map(([x, y]) => `${x * S},${S - y * S}`).join(" ")} />
      ))}
      <text x={S / 2} y={S + 30} textAnchor="middle" fontSize="11" fill="var(--ink-3)">1 − specificity</text>
      <text x={-24} y={S / 2} textAnchor="middle" fontSize="11" fill="var(--ink-3)" transform={`rotate(-90 -24 ${S / 2})`}>Sensitivity</text>
      <text x={4} y={14} fontSize="9" fill="#34c759">WHO target</text>
    </svg>
  );
}

type Bench = {
  module: string; title: string; benchmark: string;
  dataset: { name: string; n: number; positives?: number; note?: string };
  headline: { metric: string; careplix?: string; value?: number; comparator_value?: number };
  comparator?: { name: string; published?: string };
  display: { columns: string[]; rows: string[][]; footnote?: string };
  caveats?: string[];
};
const MODULE_ORDER = ["chest_xray", "head_ct", "chest_ct", "msk_xray"];

function Modules({ benchmarks }: { benchmarks: Record<string, Bench> }) {
  const list = Object.values(benchmarks).sort((a, b) => MODULE_ORDER.indexOf(a.module) - MODULE_ORDER.indexOf(b.module));
  return (
    <>
      <h2 className="mt-10 text-2xl font-semibold tracking-tight">Modules beyond TB · against Qure.ai where published</h2>
      <p className="mt-1 max-w-3xl text-sm text-ink-2">
        Each module scored on a public benchmark the models were not trained on. Qure.ai figures are as they published
        them; where Qure published none, we say so. Research testing only.
      </p>
      <div className="mt-4 space-y-5">
        {list.map((b) => (
          <div key={b.benchmark} className="card overflow-x-auto p-6">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="font-semibold">{b.title}</h3>
              <span className="text-xs text-ink-3">{b.dataset.name} · n={b.dataset.n}{b.dataset.positives != null ? ` · ${b.dataset.positives} positive` : ""}</span>
            </div>
            {b.headline?.value != null && (
              <div className="mt-3 flex flex-wrap gap-6">
                <div>
                  <div className="text-xs text-ink-3">CarePlix · {b.headline.metric}</div>
                  <div className="text-[28px] font-semibold tabular-nums tracking-tight">{b.headline.value.toFixed(3)}</div>
                </div>
                {b.headline.comparator_value != null && (
                  <div>
                    <div className="text-xs text-ink-3">{b.comparator?.name} · published</div>
                    <div className="text-[28px] font-semibold tabular-nums tracking-tight text-ink-2">{b.headline.comparator_value.toFixed(3)}</div>
                  </div>
                )}
              </div>
            )}
            <table className="mt-4 w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-ink-3">
                  {b.display.columns.map((c) => <th key={c} className="py-2 pr-3 font-medium">{c}</th>)}
                </tr>
              </thead>
              <tbody>
                {b.display.rows.map((row, i) => (
                  <tr key={i} className="border-t border-line">
                    {row.map((cell, j) => <td key={j} className={`py-2 pr-3 ${j ? "tabular-nums" : ""}`}>{cell}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
            {b.display.footnote && <p className="mt-3 text-xs text-ink-3">{b.display.footnote}</p>}
            {b.comparator?.published && !b.headline?.comparator_value && (
              <p className="mt-1 text-xs text-ink-3">{b.comparator.name}: {b.comparator.published}</p>
            )}
            {(b.caveats?.length || 0) > 0 && (
              <details className="mt-2 text-xs text-ink-3">
                <summary className="cursor-pointer">Caveats ({b.caveats!.length})</summary>
                <ul className="mt-1 list-disc space-y-1 pl-4">{b.caveats!.map((c) => <li key={c}>{c}</li>)}</ul>
              </details>
            )}
          </div>
        ))}
      </div>
    </>
  );
}

export default function Accuracy() {
  const [d, setD] = useState<Json | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    api.accuracy().then(setD).catch((e) => setErr(e.message));
  }, []);

  if (err) return <div className="rounded-2xl bg-orange-soft p-4 text-orange">{err}</div>;
  if (!d) return <div className="p-10 text-center text-ink-3">Loading…</div>;
  // module benchmarks carry a `benchmark` key and are shown in their own section, not in the TB table
  const engines = Object.entries(d.engines as Record<string, Eng & { benchmark?: string }>)
    .filter(([k, e]) => k !== "pipeline_rule" && !e.benchmark);
  const rule = d.engines.pipeline_rule as Eng | undefined;
  const heads = engines.filter(([k]) => k.startsWith("tb_head_"));
  const ci = (c?: [number, number]) => (c ? `${pct(c[0])}–${pct(c[1])}` : "");

  return (
    <div>
      <p className="text-sm font-semibold text-accent">Held-out evaluation</p>
      <h1 className="mt-1 text-[40px] font-semibold tracking-[-0.03em]">TB triage accuracy</h1>
      <p className="mt-1 max-w-3xl text-[17px] text-ink-2">
        Every engine scored on the same {d.test_set.n} held-out chest X-rays ({d.test_set.tb} with TB) that no CarePlix component
        was trained or tuned on. Source: {d.test_set.source}. Generated {new Date(d.generated_at).toLocaleString()}.
      </p>

      <div className="mt-8 grid grid-cols-1 gap-5 lg:grid-cols-[400px_minmax(0,1fr)]">
        <div className="card p-6">
          <h2 className="font-semibold">ROC curves</h2>
          <Roc engines={engines} />
          <ul className="mt-3 space-y-1 text-sm">
            {engines.filter(([, e]) => e.roc?.length).map(([k, e], i) => (
              <li key={k} className="flex items-center gap-2">
                <span className="h-2.5 w-2.5 rounded-full" style={{ background: COLORS[i % COLORS.length] }} />
                {e.label}
              </li>
            ))}
          </ul>
        </div>
        <div className="card overflow-x-auto p-6">
          <h2 className="font-semibold">Engines</h2>
          <table className="mt-3 w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-ink-3">
                <th className="py-2 pr-3 font-medium">Engine</th>
                <th className="py-2 pr-3 font-medium">AUC (95% CI)</th>
                <th className="py-2 pr-3 font-medium">Sensitivity</th>
                <th className="py-2 pr-3 font-medium">Specificity</th>
                <th className="py-2 pr-3 font-medium">Spec @ 90% sens</th>
                <th className="py-2 font-medium">WHO min</th>
              </tr>
            </thead>
            <tbody>
              {engines.map(([k, e]) => (
                <tr key={k} className="border-t border-line align-top">
                  <td className="py-3 pr-3"><div className="font-medium">{e.label}</div><div className="text-xs text-ink-3">n={e.n} · threshold {e.at_threshold?.threshold.toFixed(2)}</div></td>
                  <td className="py-3 pr-3 tabular-nums">{e.auc?.toFixed(3)}<div className="text-xs text-ink-3">{e.auc_ci?.map((v) => v.toFixed(3)).join("–")}</div></td>
                  <td className="py-3 pr-3 tabular-nums">{e.at_threshold && pct(e.at_threshold.sensitivity, 1)}<div className="text-xs text-ink-3">{ci(e.at_threshold?.sensitivity_ci)}</div></td>
                  <td className="py-3 pr-3 tabular-nums">{e.at_threshold && pct(e.at_threshold.specificity, 1)}<div className="text-xs text-ink-3">{ci(e.at_threshold?.specificity_ci)}</div></td>
                  <td className="py-3 pr-3 tabular-nums">{e.spec_at_90_sens != null ? pct(e.spec_at_90_sens, 1) : "–"}</td>
                  <td className="py-3">
                    <span className={`pill ${e.at_threshold?.meets_who_minimal ? "bg-green-soft text-green" : "bg-red-soft text-red"}`}>
                      {e.at_threshold?.meets_who_minimal ? "Meets" : "Below"}
                    </span>
                  </td>
                </tr>
              ))}
              {rule?.at_threshold && (
                <tr className="border-t border-line">
                  <td className="py-3 pr-3"><div className="font-medium">{rule.label}</div><div className="text-xs text-ink-3">n={rule.n} · binary rule</div></td>
                  <td className="py-3 pr-3 text-ink-3">–</td>
                  <td className="py-3 pr-3 tabular-nums">{pct(rule.at_threshold.sensitivity, 1)}<div className="text-xs text-ink-3">{ci(rule.at_threshold.sensitivity_ci)}</div></td>
                  <td className="py-3 pr-3 tabular-nums">{pct(rule.at_threshold.specificity, 1)}<div className="text-xs text-ink-3">{ci(rule.at_threshold.specificity_ci)}</div></td>
                  <td className="py-3 pr-3">–</td>
                  <td className="py-3"><span className={`pill ${rule.at_threshold.meets_who_minimal ? "bg-green-soft text-green" : "bg-red-soft text-red"}`}>{rule.at_threshold.meets_who_minimal ? "Meets" : "Below"}</span></td>
                </tr>
              )}
            </tbody>
          </table>
          <p className="mt-4 text-xs text-ink-3">
            WHO target product profile for a TB triage test: minimal sensitivity ≥90% with specificity ≥70%; optimal ≥95% / ≥80%.
            Confidence intervals: bootstrap (AUC) and Wilson (sensitivity, specificity).
          </p>
        </div>
      </div>

      {d.benchmarks && Object.keys(d.benchmarks).length > 0 && <Modules benchmarks={d.benchmarks} />}

      <h2 className="mt-10 text-2xl font-semibold tracking-tight">TB head candidates · both operating points</h2>
      <p className="mt-1 max-w-3xl text-sm text-ink-2">
        Standard = threshold for ≥90% sensitivity on development data. High-sensitivity = ≥95% on development data, the
        point the engine uses for triage (declared before MedSigLIP results existed; post-hoc for heads already evaluated).
        External = trained on Shenzhen only, tested on Montgomery (a different country and scanner).
      </p>
      <div className="mt-4 grid grid-cols-1 gap-5 lg:grid-cols-2">
        {heads.map(([k, e]: [string, Json]) => {
          const hs = e.high_sensitivity, ext = e.external, exh = e.external_high_sensitivity;
          const cell = (t: Json) => `${pct(t.sensitivity, 1)} / ${pct(t.specificity, 1)}`;
          return (
            <div key={k} className="card p-6">
              <div className="flex items-baseline justify-between">
                <h3 className="font-semibold">{e.label}</h3>
                <span className="text-xs text-ink-3">{e.version}</span>
              </div>
              <table className="mt-3 w-full text-sm">
                <thead><tr className="text-left text-xs text-ink-3"><th className="py-1.5 font-medium" /><th className="py-1.5 font-medium">AUC</th><th className="py-1.5 font-medium">Sens / spec (standard)</th><th className="py-1.5 font-medium">Sens / spec (high-sens)</th></tr></thead>
                <tbody>
                  <tr className="border-t border-line"><td className="py-2 text-ink-3">Held-out test (n={e.n})</td><td className="py-2 tabular-nums">{e.auc.toFixed(3)}</td><td className="py-2 tabular-nums">{cell(e.at_threshold)}</td><td className="py-2 tabular-nums">{cell(hs)}</td></tr>
                  <tr className="border-t border-line"><td className="py-2 text-ink-3">New hospital (n={ext.n})</td><td className={`py-2 tabular-nums ${ext.auc < 0.85 ? "font-semibold text-red" : ""}`}>{ext.auc.toFixed(3)}</td><td className="py-2 tabular-nums">{cell(ext.at_threshold)}</td><td className="py-2 tabular-nums">{cell(exh)}</td></tr>
                </tbody>
              </table>
              <p className="mt-3 text-xs text-ink-3">
                High-sensitivity point {e.high_sensitivity_prespecified ? "pre-specified" : "chosen after this head's standard-point results were seen (post-hoc)"}.
                {e.calibration ? ` Brier ${e.calibration.brier.toFixed(3)}, ECE ${e.calibration.ece.toFixed(3)}.` : ""}
                {ext.auc < 0.85 ? " Fails the external-site check: likely learned scanner or site shortcuts." : ""}
              </p>
            </div>
          );
        })}
      </div>
    </div>
  );
}
