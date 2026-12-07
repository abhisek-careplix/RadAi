"use client";

import { useEffect, useState } from "react";
import { type Json, api } from "@/lib/api";

const TASK_LABEL: Record<string, string> = {
  tb_screen: "TB screening", quality: "Image quality", findings: "Other findings", localize: "Localisation",
  report: "Report drafting", second_opinion: "Independent second read",
};

function Gate({ ok, label, reasons }: { ok: boolean; label: string; reasons: string[] }) {
  return (
    <div className="text-xs">
      <span className={`pill ${ok ? "bg-green-soft text-green" : "bg-red-soft text-red"}`}>{label} {ok ? "passed" : "blocked"}</span>
      {!ok && <ul className="mt-1 list-disc pl-4 text-ink-3">{reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
    </div>
  );
}

export default function Registry() {
  const [reg, setReg] = useState<Json | null>(null);
  const [status, setStatus] = useState<Json | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    api.registry().then(setReg).catch((e) => setErr(e.message));
    api.status().then(setStatus).catch(() => {});
  }, []);
  const avail: string[] = status?.available_models || [];
  const svc = status?.services || {};

  return (
    <div>
      <p className="text-sm font-semibold text-accent">CarePlix Engine</p>
      <h1 className="mt-1 text-[40px] font-semibold tracking-[-0.03em]">Model registry</h1>
      <p className="mt-1 max-w-3xl text-[17px] text-ink-2">
        For each task the engine uses the best model that has passed <b>both</b> the licence gate and the performance gate.
        Everything else runs in shadow: logged for evaluation, never used clinically. Combining models is not assumed to help.
      </p>
      {err && <div className="mt-4 rounded-2xl bg-red-soft p-4 text-sm text-red">{err}</div>}
      {reg && (
        <div className="mt-4 flex flex-wrap gap-2 text-xs">
          <span className="pill bg-accent-soft text-accent">Engine {reg.engine_version}</span>
          <span className={`pill ${reg.mode === "clinical" ? "bg-green-soft text-green" : "bg-orange-soft text-orange"}`}>{reg.mode} mode</span>
          <span className="pill bg-line text-ink-2">registry {reg.registry_digest}</span>
          {svc.orthanc && <span className={`pill ${svc.orthanc.ok ? "bg-green-soft text-green" : "bg-red-soft text-red"}`}>PACS {svc.orthanc.ok ? "connected" : "offline"}</span>}
          {svc.medgemma && <span className={`pill ${svc.medgemma.ok ? "bg-green-soft text-green" : "bg-red-soft text-red"}`}>MedGemma {svc.medgemma.ok ? "serving" : "offline"}</span>}
          {svc.gemini && <span className={`pill ${svc.gemini.ok ? "bg-green-soft text-green" : "bg-orange-soft text-orange"}`}>Gemini {svc.gemini.ok ? "configured" : "needs key / Vertex"}</span>}
        </div>
      )}

      <div className="mt-8 space-y-5">
        {reg && Object.entries(reg.tasks as Record<string, Json[]>).map(([task, rows]) => {
          const def = reg.task_definitions[task];
          return (
            <div key={task} className="card p-6">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="text-xl font-semibold tracking-tight">{TASK_LABEL[task] || task}</h2>
                <span className="text-xs text-ink-3">
                  {def.gate?.kind === "metrics"
                    ? `Gate: ${Object.entries(def.gate.min).map(([k, v]) => `${k.replace(/_/g, " ")} ≥ ${v}`).join(" · ")}`
                    : "Gate: no validated test set yet (advisory only)"}
                </span>
              </div>
              <p className="mt-1 text-sm text-ink-2">{def.description}</p>
              <div className="mt-4 grid grid-cols-1 gap-3 lg:grid-cols-2">
                {rows.map((a) => (
                  <div key={a.model} className="rounded-2xl border border-line p-4">
                    <div className="flex items-center justify-between gap-2">
                      <div className="font-medium">{a.name}</div>
                      <div className="flex gap-1.5">
                        <span className="pill bg-line text-ink-2">{a.tier}</span>
                        <span className={`pill ${a.status === "production" ? "bg-green-soft text-green" : "bg-orange-soft text-orange"}`}>{a.status}</span>
                      </div>
                    </div>
                    <div className="mt-1 text-xs text-ink-3">{avail.includes(a.model) ? "Available on this server" : "Not running here"}</div>
                    {Object.keys(a.metrics || {}).length > 0 && (
                      <div className="mt-2 grid grid-cols-3 gap-2 text-xs">
                        {Object.entries(a.metrics as Record<string, number>).map(([k, v]) => (
                          <div key={k}><div className="text-ink-3">{k.replace(/_/g, " ")}</div><div className="tabular-nums font-medium">{Number(v).toFixed(3)}</div></div>
                        ))}
                      </div>
                    )}
                    <div className="mt-3 space-y-2">
                      <Gate ok={a.licence_gate.passed} label="Licence" reasons={a.licence_gate.reasons} />
                      <Gate ok={a.performance_gate.passed} label="Performance" reasons={a.performance_gate.reasons} />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>

      {reg && (
        <div className="card mt-5 overflow-x-auto p-6">
          <h2 className="text-xl font-semibold tracking-tight">Licences</h2>
          <table className="mt-3 w-full text-sm">
            <thead><tr className="text-left text-xs text-ink-3"><th className="py-2 pr-3 font-medium">Model / data</th><th className="py-2 pr-3 font-medium">Licence</th><th className="py-2 pr-3 font-medium">Commercial use</th><th className="py-2 font-medium">Status</th></tr></thead>
            <tbody>
              {Object.entries(reg.models as Record<string, Json>).map(([k, m]) => (
                <tr key={k} className="border-t border-line align-top">
                  <td className="py-2.5 pr-3 font-medium">{m.name}<div className="text-xs font-normal text-ink-3">{m.tier}{m.integrated === false ? " · not integrated" : ""}</div></td>
                  <td className="py-2.5 pr-3 text-ink-2">{m.licence?.weights || m.licence?.code || "–"}</td>
                  <td className="py-2.5 pr-3 capitalize">{String(m.licence?.commercial || "–").replace(/_/g, " ")}</td>
                  <td className="py-2.5 text-xs text-ink-3">{m.licence?.verified ? "Signed off" : "Awaiting legal sign-off"}</td>
                </tr>
              ))}
              {Object.entries((reg.datasets || {}) as Record<string, Json>).map(([k, d]) => (
                <tr key={k} className="border-t border-line align-top">
                  <td className="py-2.5 pr-3 font-medium">{d.name}<div className="text-xs font-normal text-ink-3">dataset</div></td>
                  <td className="py-2.5 pr-3 text-ink-2">{d.licence || "none stated"}</td>
                  <td className="py-2.5 pr-3 capitalize">{String(d.commercial).replace(/_/g, " ")}</td>
                  <td className="py-2.5 text-xs text-ink-3">{d.verified ? "Signed off" : "Awaiting legal sign-off"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
