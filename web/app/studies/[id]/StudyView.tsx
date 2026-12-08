"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ModuleSummary } from "@/components/module";
import { useMe } from "@/lib/me";
import { Bar, EngineBadge, Priority, Section } from "@/components/ui";
import { api, type Json, type Measured, type ModuleFinding, type Study } from "@/lib/api";

const ENGINE_NAMES: Record<string, string> = {
  medsiglip: "MedSigLIP", "rad-dino": "RAD-DINO", torchxrayvision: "TorchXRayVision",
  "tb-head-medsiglip": "TB head · MedSigLIP", "tb-head-raddino": "TB head · RAD-DINO", "tb-head-xrv": "TB head · XRV",
  "medgemma-2-26b": "MedGemma 2 26B", "medgemma-2-e4b": "MedGemma 2 E4B", gemini: "Gemini (independent reader)",
};

type Tab = "summary" | "panel" | "findings" | "report" | "engines";

export default function StudyView() {
  const { id } = useParams<{ id: string }>();
  const [study, setStudy] = useState<Study | null>(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState<Tab>("summary");
  const [heat, setHeat] = useState(true);
  const [boxes, setBoxes] = useState(true);
  const [zoom, setZoom] = useState(1);
  const [contrast, setContrast] = useState(100);
  const [bright, setBright] = useState(100);
  const [invert, setInvert] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const [reviewer, setReviewer] = useState("");
  const [saving, setSaving] = useState("");
  const me = useMe();
  const signer = me.email || reviewer;

  const load = useCallback(() => {
    api.study(id).then((s) => { setStudy(s); setErr(""); }).catch((e) => setErr(e.message));
  }, [id]);

  const status = study?.analysis?.status;
  const panelBusy = Object.values(study?.analysis?.result?.panel || {}).some((p) => p.status === "running");
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (status !== "queued" && status !== "running" && !panelBusy) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [status, panelBusy, load]);

  if (err) return <div className="rounded-2xl bg-red-soft p-4 text-red">{err}</div>;
  if (!study) return <div className="p-10 text-center text-ink-3">Loading study…</div>;

  const a = study.analysis;
  const r = a?.result;
  const running = status === "queued" || status === "running";
  const isCxr = !study.module || study.module === "chest_xray";
  const tabs: Tab[] = isCxr ? ["summary", "panel", "findings", "report", "engines"] : ["summary", "report", "engines"];
  const text = draft ?? study.report?.text ?? "";

  async function save(state: "draft" | "reviewed") {
    setSaving("Saving…");
    try {
      const s = await api.saveReport(study!.id, { text, status: state, reviewer: signer });
      setStudy(s);
      setDraft(null);
      setSaving(state === "reviewed" ? "Marked reviewed" : "Draft saved");
    } catch (e) {
      setSaving((e as Error).message);
    }
  }

  async function rerun() {
    await api.reanalyze(study!.id);
    load();
  }

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <Link href="/" className="text-sm text-accent">‹ Worklist</Link>
          <h1 className="mt-1 flex items-center gap-3 text-[32px] font-semibold tracking-[-0.025em]">
            {study.label} <Priority triage={study.triage} status={study.status} />
          </h1>
          <p className="text-sm text-ink-3">
            {study.id} · {({ chest_xray: "Chest X-ray", msk_xray: "Bone X-ray", head_ct: "Head CT", chest_ct: "Chest CT" } as Record<string, string>)[study.module || "chest_xray"]} · {study.source === "pacs" ? "Received from PACS" : "Uploaded"} ·{" "}
            {new Date(study.created_at).toLocaleString()}
          </p>
        </div>
        <div className="flex gap-2">
          <a className="btn btn-quiet" href={study.ohif_url} target="_blank" rel="noreferrer">Open in OHIF ↗</a>
          <button className="btn btn-quiet" onClick={rerun} disabled={running}>Re-run AI</button>
        </div>
      </div>

      <div className="mt-6 grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_420px]">
        {/* Viewer */}
        <div className="card overflow-hidden">
          <div className="relative flex h-[min(78vh,860px)] items-center justify-center overflow-hidden bg-[var(--viewer)]">
            <div
              className="relative transition-transform duration-150"
              style={{ transform: `scale(${zoom})`, maxHeight: "100%", maxWidth: "100%" }}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={`/api/studies/${study.id}/image`}
                alt={isCxr ? "Chest radiograph" : "Study image"}
                className="block max-h-[min(78vh,860px)] max-w-full select-none"
                style={{ filter: `contrast(${contrast}%) brightness(${bright}%) invert(${invert ? 1 : 0})` }}
                draggable={false}
              />
              {heat && a?.has_heatmap && (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={`/api/analyses/${a.id}/heatmap`} alt="" className="pointer-events-none absolute inset-0 h-full w-full mix-blend-screen" />
              )}
              {boxes && r?.regions?.map((g, i) => (
                <div
                  key={i}
                  className="pointer-events-none absolute rounded-md border-2 border-dashed border-[#ffd60a]"
                  style={{ left: `${g.box[0] * 100}%`, top: `${g.box[1] * 100}%`, width: `${g.box[2] * 100}%`, height: `${g.box[3] * 100}%` }}
                >
                  <span className="absolute -top-6 left-0 whitespace-nowrap rounded-md bg-black/75 px-1.5 py-0.5 text-[11px] text-[#ffd60a]">
                    {g.label}
                  </span>
                </div>
              ))}
            </div>
            {running && (
              <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/80 to-transparent p-5 text-sm text-white">
                <div className="flex items-center gap-2"><span className="h-2 w-2 animate-pulse rounded-full bg-[#2997ff]" /> AI engines are reading this study…</div>
              </div>
            )}
            <div className="absolute left-4 top-4 rounded-lg bg-black/60 px-2 py-1 text-[11px] text-white/80">
              Research preview · Not diagnostic
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-3 text-[13px]">
            <Toggle on={heat} set={setHeat} label="Heatmap" disabled={!a?.has_heatmap} />
            <Toggle on={boxes} set={setBoxes} label="Regions" disabled={!r?.regions?.length} />
            <Toggle on={invert} set={setInvert} label="Invert" />
            <span className="mx-1 h-5 w-px bg-line" />
            <button className="rounded-full px-2.5 py-1 hover:bg-line" onClick={() => setZoom((z) => Math.max(1, z - 0.25))}>−</button>
            <span className="w-12 text-center tabular-nums text-ink-2">{Math.round(zoom * 100)}%</span>
            <button className="rounded-full px-2.5 py-1 hover:bg-line" onClick={() => setZoom((z) => Math.min(4, z + 0.25))}>+</button>
            <label className="ml-auto flex items-center gap-2 text-ink-3">Contrast
              <input type="range" min={50} max={200} value={contrast} onChange={(e) => setContrast(+e.target.value)} className="w-24 accent-[var(--accent)]" />
            </label>
            <label className="flex items-center gap-2 text-ink-3">Light
              <input type="range" min={50} max={180} value={bright} onChange={(e) => setBright(+e.target.value)} className="w-24 accent-[var(--accent)]" />
            </label>
          </div>
          {r?.heatmap_source && heat && (
            <div className="border-t border-line px-4 py-2.5 text-xs text-ink-3">
              Evidence map: {r.heatmap_source}. It shows where the model found its evidence, not a confirmed lesion outline.
            </div>
          )}
        </div>

        {/* Insight panel */}
        <div className="card flex min-h-[600px] flex-col">
          <div className="flex gap-1 border-b border-line p-2">
            {tabs.map((t) => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={`flex-1 rounded-full px-3 py-1.5 text-[13px] font-medium capitalize ${tab === t ? "bg-ink text-card" : "text-ink-2 hover:bg-line"}`}
              >
                {t === "panel" ? "Models" : t}
              </button>
            ))}
          </div>
          <div className="flex-1 overflow-y-auto p-5">
            {!a || running ? (
              <div className="py-16 text-center text-ink-3">
                <div className="mx-auto mb-4 h-8 w-8 animate-spin rounded-full border-2 border-line border-t-accent" />
                CarePlix Engine is routing this study through its validated models…
              </div>
            ) : a.status === "failed" ? (
              <div className="rounded-2xl bg-red-soft p-4 text-sm text-red">Analysis failed: {a.error}</div>
            ) : tab === "summary" ? (
              isCxr ? <Summary study={study} /> : <ModuleSummary study={study} />
            ) : tab === "panel" ? (
              <ModelPanel study={study} reload={load} />
            ) : tab === "findings" ? (
              <Findings study={study} />
            ) : tab === "report" ? (
              <div className="flex h-full flex-col">
                <div className="mb-3 rounded-2xl bg-orange-soft px-4 py-3 text-xs text-orange">
                  Drafted by MedGemma from the engine&apos;s verified findings only. Edit it, and only mark it reviewed after you have read the images yourself.
                </div>
                {r && r.unsupported?.length > 0 && (
                  <div className="mb-3 rounded-2xl bg-red-soft px-4 py-3 text-xs text-red">
                    <div className="font-semibold">Engine check: {r.unsupported.length} statement(s) not backed by verified findings</div>
                    <ul className="mt-1 list-disc pl-4">{r.unsupported.map((u, i) => <li key={i}>“{u.sentence}” · {u.concept}</li>)}</ul>
                  </div>
                )}
                <textarea
                  value={text}
                  onChange={(e) => setDraft(e.target.value)}
                  className="min-h-[360px] flex-1 resize-y rounded-2xl border border-line bg-transparent p-4 font-mono text-[12.5px] leading-relaxed outline-none focus:border-accent"
                  placeholder="No draft report was produced."
                />
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  {me.email ? (
                    <span className="min-w-0 flex-1 truncate px-1 text-sm text-ink-2">Signing as <span className="font-medium text-ink">{me.email}</span></span>
                  ) : (
                    <input
                      value={reviewer}
                      onChange={(e) => setReviewer(e.target.value)}
                      placeholder="Reviewer name"
                      className="min-w-0 flex-1 rounded-full border border-line bg-transparent px-4 py-2 text-sm outline-none focus:border-accent"
                    />
                  )}
                  <button className="btn btn-quiet" onClick={() => save("draft")}>Save draft</button>
                  <button className="btn btn-primary" onClick={() => save("reviewed")} disabled={!signer.trim()}>Mark reviewed</button>
                </div>
                <div className="mt-2 text-xs text-ink-3">
                  {saving || (study.report ? `Status: ${study.report.status}${study.report.reviewer ? ` by ${study.report.reviewer}` : ""}` : "")}
                </div>
              </div>
            ) : (
              <Engines study={study} />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function Toggle({ on, set, label, disabled }: { on: boolean; set: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button
      disabled={disabled}
      onClick={() => set(!on)}
      className={`rounded-full px-3 py-1 disabled:opacity-30 ${on && !disabled ? "bg-accent-soft text-accent" : "text-ink-2 hover:bg-line"}`}
    >
      {label}
    </button>
  );
}

function GateBadge({ validated }: { validated?: boolean }) {
  return validated ? (
    <span className="pill bg-green-soft text-green">Validated</span>
  ) : (
    <span className="pill bg-orange-soft text-orange">Research · not gate-cleared</span>
  );
}

function Summary({ study }: { study: Study }) {
  const r = study.analysis!.result!;
  const tb = r.tb;
  const so = r.second_opinion;
  const callTone: Record<string, string> = {
    positive: "bg-red-soft text-red", indeterminate: "bg-orange-soft text-orange",
    negative: "bg-green-soft text-green", unavailable: "bg-line text-ink-2",
  };
  const sc = study.screening;
  return (
    <div>
      {sc && (
        <Section title="Step 1 · Screen" aside={sc.site || undefined}>
          <Link href={`/screenings/${sc.id}`} className="block rounded-2xl bg-bg p-4 text-sm hover:bg-line">
            <div className="font-semibold">{sc.person_ref || "Screened person"} · {sc.intake.age ?? "?"} {sc.intake.sex}</div>
            <div className="mt-0.5 text-ink-2">{sc.result.reasons.join(" · ")}</div>
            {sc.cough?.primary && typeof sc.cough.models[sc.cough.primary]?.score === "number" && (
              <div className="mt-0.5 text-xs text-ink-3">
                Cough score {sc.cough.models[sc.cough.primary].score!.toFixed(2)} ({sc.cough.counts_in_decision ? "validated" : "research only"})
              </div>
            )}
          </Link>
        </Section>
      )}
      <Section title="Suggested priority" aside={`Engine ${r.engine_version} · ${r.mode} mode`}>
        <div className={`rounded-2xl p-4 ${r.triage.priority === "review first" ? "bg-red-soft" : r.triage.priority === "routine" ? "bg-green-soft" : "bg-orange-soft"}`}>
          <div className="text-[17px] font-semibold capitalize">{r.triage.priority}</div>
          <ul className="mt-1 space-y-0.5 text-sm text-ink-2">
            {r.triage.reasons.length ? r.triage.reasons.map((x) => <li key={x}>{x}</li>) : <li>No validated signal raised priority.</li>}
          </ul>
          <div className="mt-2 text-xs text-ink-3">Decision support only. The reading clinician decides; nothing is acted on automatically.</div>
        </div>
      </Section>

      <Section title="Image quality" aside={r.quality.status}>
        <p className="text-sm text-ink-2">
          {r.quality.status === "unchecked" ? r.quality.reason : `${r.quality.projection} view, quality ${r.quality.image_quality}. ${r.quality.reason}`}
        </p>
      </Section>

      <Section title="TB screening" aside={tb ? tb.name : undefined}>
        {tb ? (
          <div className="rounded-2xl border border-line p-4">
            <div className="flex items-center justify-between gap-2">
              <span className={`pill text-sm capitalize ${callTone[tb.call]}`}>{tb.call}</span>
              <GateBadge validated={tb.validated} />
            </div>
            <div className="mt-3 flex items-baseline gap-2">
              <span className="text-[34px] font-semibold tabular-nums tracking-tight">{tb.score.toFixed(2)}</span>
              <span className="text-sm text-ink-3">threshold {tb.threshold.toFixed(2)} ± {tb.band ?? 0} ({tb.operating_point?.replace("_", " ")})</span>
            </div>
            <div className="relative mt-2 h-2 rounded-full bg-line">
              <div className="absolute h-full rounded-full bg-orange-soft" style={{ left: `${Math.max(0, tb.threshold - (tb.band ?? 0)) * 100}%`, width: `${2 * (tb.band ?? 0) * 100}%` }} />
              <div className={`h-full rounded-full ${tb.call === "positive" ? "bg-red" : tb.call === "negative" ? "bg-green" : "bg-orange"}`} style={{ width: `${tb.score * 100}%` }} />
              <div className="absolute -top-1 h-4 w-0.5 bg-ink" style={{ left: `${tb.threshold * 100}%` }} />
            </div>
            <div className="mt-2 text-xs text-ink-3">
              Held-out test AUC {String(tb.metrics.test_auc ?? "–")} · external-site AUC {String(tb.metrics.external_auc ?? "–")}.
              A positive call means &ldquo;refer for confirmatory testing&rdquo;, never a diagnosis.
            </div>
            {tb.gates && !tb.validated && (
              <div className="mt-3 rounded-xl bg-line/50 p-3 text-xs text-ink-2">
                <div className="font-medium text-ink">Why it is not cleared for clinical use</div>
                <ul className="mt-1 list-disc pl-4">
                  {[...tb.gates.licence_gate.reasons, ...tb.gates.performance_gate.reasons].map((x) => <li key={x}>{x}</li>)}
                </ul>
              </div>
            )}
          </div>
        ) : (
          <div className="text-sm text-ink-3">No TB model available for this study.</div>
        )}
      </Section>

      {(r.disagreements.length > 0 || so) && (
        <Section title="Independent reader & disagreement">
          {so && (
            <p className="text-sm text-ink-2">
              {so.model}: TB likelihood {so.tb_likelihood}/100{so.observed_findings.length ? ` · sees ${so.observed_findings.join(", ")}` : " · no abnormality seen"}.
            </p>
          )}
          <ul className="mt-2 space-y-1.5">
            {r.disagreements.map((d, i) => (
              <li key={i} className={`rounded-xl p-2.5 text-xs ${d.escalates ? "bg-red-soft text-red" : "bg-line/50 text-ink-2"}`}>
                {d.escalates ? "Escalated · " : ""}{d.detail}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {r.report_parts?.patient_summary && (
        <Section title="For the patient (draft)">
          <p className="rounded-2xl bg-accent-soft p-4 text-sm leading-relaxed">{r.report_parts.patient_summary}</p>
        </Section>
      )}
    </div>
  );
}

function Findings({ study }: { study: Study }) {
  const r = study.analysis!.result!;
  const zs = r.observations.filter((o) => o.model === "medsiglip");
  const xr = r.observations.filter((o) => o.model === "torchxrayvision");
  return (
    <div>
      <Section title="Verified findings">
        <div className="rounded-2xl border border-line p-4 text-sm">
          <div>TB screening: <span className="font-semibold capitalize">{r.verified?.tb_screening?.result}</span>
            {r.verified?.tb_screening?.evidence_location?.length ? ` · evidence in ${r.verified.tb_screening.evidence_location.join(", ")}` : ""}</div>
          <div className="mt-1 text-ink-3">Other findings: {typeof r.verified?.other_findings === "string"
            ? r.verified.other_findings
            : (r.verified?.other_findings as { name: string }[] | undefined)?.map((f) => f.name).join(", ")}</div>
        </div>
      </Section>
      {(r.findings?.length || 0) > 0 && <XraydarFindings findings={r.findings!} urgency={r.xraydar_urgency} />}
      {r.tb_shadow?.length > 0 && (
        <Section title="Shadow TB models" aside="logged for evaluation">
          {r.tb_shadow.map((t) => (
            <div key={t.model} className="flex items-center justify-between border-b border-line py-2 text-sm last:border-0">
              <span>{t.name}</span>
              <span className="tabular-nums text-ink-2">{t.score.toFixed(2)} / {t.threshold.toFixed(2)} · {t.flag ? "positive" : "negative"}</span>
            </div>
          ))}
        </Section>
      )}
      <Section title="Unvalidated observations" aside="not used for triage or reports">
        {zs.length === 0 && xr.length === 0 && <div className="text-sm text-ink-3">None.</div>}
        {zs.map((f) => <Bar key={"z" + f.name} name={`${f.name} · MedSigLIP zero-shot`} value={f.score} />)}
        {xr.slice(0, 8).map((f) => <Bar key={"x" + f.name} name={`${f.name} · TorchXRayVision`} value={f.score} />)}
      </Section>
      <p className="mt-6 text-xs text-ink-3">These observations come from models without a validated test set for the finding. Shown for research only.</p>
    </div>
  );
}

const URGENCY_TONE: Record<string, string> = { critical: "text-red", urgent: "text-orange", "non-urgent": "text-ink-2", normal: "text-ink-3" };

function XraydarFindings({ findings, urgency }: { findings: ModuleFinding[]; urgency?: string }) {
  const [all, setAll] = useState(false);
  const flagged = findings.filter((f) => f.flag);
  const gate = findings[0]?.validated ? "gate-cleared" : "research only";
  const shown = all ? findings : flagged.length ? flagged : findings.slice(0, 5);
  return (
    <Section title="Findings · X-Raydar" aside={`${flagged.length} of ${findings.length} over threshold · ${gate}`}>
      {urgency && (
        <div className="mb-2 text-sm">Overall urgency: <span className={`font-semibold capitalize ${URGENCY_TONE[urgency] || ""}`}>{urgency}</span></div>
      )}
      {flagged.length === 0 && !all && <p className="mb-1 text-sm text-ink-3">No finding over the 0.50 threshold. Highest scores:</p>}
      {shown.map((f) => (
        <Bar key={f.name} name={`${f.name}${f.flag && f.urgency ? ` · ${f.urgency}` : ""}`} value={f.score} strong={f.flag}
          note={`threshold ${f.threshold.toFixed(2)}`} />
      ))}
      <button className="mt-2 text-xs text-accent" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${findings.length}`}</button>
      {!findings[0]?.validated && (
        <p className="mt-2 text-xs text-ink-3">X-Raydar has not passed the CarePlix findings gate; findings can only raise priority. Academic, non-commercial licence.</p>
      )}
    </Section>
  );
}

function Engines({ study }: { study: Study }) {
  const r = study.analysis!.result!;
  const [audit, setAudit] = useState<Json[] | null>(null);
  useEffect(() => { api.audit(study.id).then(setAudit).catch(() => setAudit([])); }, [study.id]);
  return (
    <div>
      <Section title="Engine trace" aside={`${r.audit?.seconds ?? "–"}s · registry ${r.audit?.registry_digest ?? ""}`}>
        <ul className="divide-y divide-line">
          {(r.audit?.steps || []).map((e: Json, i: number) => (
            <li key={i} className="flex items-start justify-between gap-3 py-2.5">
              <div className="min-w-0">
                <div className="text-sm font-medium">{ENGINE_NAMES[e.model] || e.model}</div>
                <div className="text-xs text-ink-3">{e.task} · {e.role}{e.detail ? ` · ${e.detail}` : ""}</div>
              </div>
              <div className="flex items-center gap-2">
                {e.seconds != null && <span className="text-xs tabular-nums text-ink-3">{e.seconds}s</span>}
                <EngineBadge state={e.state} />
              </div>
            </li>
          ))}
        </ul>
        <div className="mt-2 break-all text-[11px] text-ink-3">Image SHA-256 {r.audit?.image_sha256}</div>
      </Section>
      <Section title="Audit log">
        <ul className="space-y-1 text-xs text-ink-2">
          {(audit || []).map((e, i) => (
            <li key={i}>{new Date(e.at).toLocaleString()} · {e.actor} · {e.kind.replace(/_/g, " ")}</li>
          ))}
        </ul>
      </Section>
      <Section title="PACS">
        <p className="text-sm text-ink-2">
          {r.pacs_writeback === true ? "Evidence map stored in Orthanc as a research series (visible in OHIF)." : `Write-back: ${r.pacs_writeback ?? "off"}`}
        </p>
      </Section>
    </div>
  );
}

function MeasuredCell({ m }: { m?: Measured }) {
  if (!m || m.auc == null) return <span className="text-ink-3">Not yet measured</span>;
  return (
    <span className="tabular-nums">
      AUC {m.auc.toFixed(2)}
      {m.auc_ci ? <span className="text-ink-3"> ({m.auc_ci[0].toFixed(2)}–{m.auc_ci[1].toFixed(2)})</span> : null}
      {m.sensitivity != null && m.specificity != null ? (
        <span className="text-ink-3"> · sens {(m.sensitivity * 100).toFixed(0)}% / spec {(m.specificity * 100).toFixed(0)}%</span>
      ) : null}
      {m.coverage && m.coverage !== `${m.n}/${m.n}` ? <span className="text-ink-3"> · {m.coverage} images</span> : null}
    </span>
  );
}

function Row({ name, role, opinion, measured, action }: { name: string; role: string; opinion: React.ReactNode; measured?: Measured; action?: React.ReactNode }) {
  const tone = role === "decides" ? "bg-green-soft text-green" : role === "escalates" ? "bg-accent-soft text-accent" : "bg-line text-ink-2";
  return (
    <li className="py-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">{name}</span>
        <span className={`pill ${tone}`}>{role}</span>
      </div>
      <div className="mt-1 text-sm">{opinion}</div>
      <div className="mt-1 text-xs">On our test set: <MeasuredCell m={measured} /></div>
      {action}
    </li>
  );
}

function ModelPanel({ study, reload }: { study: Study; reload: () => void }) {
  const r = study.analysis!.result!;
  const [info, setInfo] = useState<{ readers: { id: string; name: string; measured: Measured }[]; measured: Record<string, Measured> } | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api.panel().then(setInfo).catch((e) => setErr(e.message)); }, []);
  const tbKey = (m?: string) => (m ? m.replace("tb-head-", "tb_head_") : undefined);
  const zs = r.observations.find((o) => o.model === "medsiglip" && o.name.startsWith("Upper-lobe"));
  const lung = r.observations.filter((o) => o.model === "torchxrayvision").reduce((a, o) => Math.max(a, o.score), 0);
  async function run(reader: string) {
    setErr("");
    try { await api.runPanel(study.id, reader); reload(); } catch (e) { setErr((e as Error).message); }
  }
  return (
    <div>
      <p className="text-xs text-ink-3">
        Every pre-trained model&apos;s read of this image, next to how it scored on our 160 held-out X-rays. Only the TB model
        marked &ldquo;decides&rdquo; sets the suggested priority; the independent reader can only raise it. The rest are shown for comparison.
      </p>
      {err && <div className="mt-3 rounded-xl bg-red-soft p-3 text-xs text-red">{err}</div>}
      <ul className="mt-2 divide-y divide-line">
        {r.tb && (
          <Row name={r.tb.name || "TB model"} role="decides"
            opinion={<>TB score {r.tb.score.toFixed(2)} vs threshold {r.tb.threshold.toFixed(2)} → <b className="capitalize">{r.tb.call}</b></>}
            measured={info?.measured[tbKey(r.tb.model) || ""]} />
        )}
        {r.second_opinion && (
          <Row name={`Gemini · ${r.second_opinion.model}`} role="escalates"
            opinion={<>TB likelihood {r.second_opinion.tb_likelihood}/100 · {r.second_opinion.observed_findings.slice(0, 3).join(", ") || "no abnormality seen"}</>}
            measured={info?.measured.gemini} />
        )}
        {r.tb_shadow?.map((t) => (
          <Row key={t.model} name={t.name} role="research only"
            opinion={<>TB score {t.score.toFixed(2)} vs {t.threshold.toFixed(2)} → {t.flag ? "positive" : "negative"}</>}
            measured={info?.measured[tbKey(t.model) || ""]} />
        ))}
        {zs && (
          <Row name="MedSigLIP zero-shot (TB pattern prompt)" role="research only"
            opinion={<>Preference for &ldquo;upper-lobe opacity or cavitation&rdquo;: {zs.score.toFixed(2)}</>}
            measured={info?.measured.medsiglip} />
        )}
        {lung > 0 && (
          <Row name="TorchXRayVision (strongest lung finding)" role="research only"
            opinion={<>Max lung-finding score {lung.toFixed(2)} (0.50 = its operating point)</>}
            measured={info?.measured.xrv_abnormal} />
        )}
        {info?.readers.map((rd) => {
          const p = r.panel?.[rd.id];
          return (
            <Row key={rd.id} name={rd.name} role="research only" measured={rd.measured}
              opinion={
                !p ? <span className="text-ink-3">Not asked yet</span>
                : p.status === "running" ? <span className="text-accent">Reading… (CPU models can take a minute or two)</span>
                : p.status === "failed" ? <span className="text-red">{p.detail}</span>
                : <>TB likelihood {p.tb_likelihood}/100 · {p.key_finding} <span className="text-ink-3">({p.seconds}s)</span></>
              }
              action={
                <button className="btn btn-quiet mt-2 !px-3 !py-1 text-xs" disabled={p?.status === "running"} onClick={() => run(rd.id)}>
                  {p ? "Ask again" : `Ask ${rd.name}`}
                </button>
              } />
          );
        })}
      </ul>
    </div>
  );
}
