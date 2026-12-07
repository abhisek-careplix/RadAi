"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Priority } from "@/components/ui";
import { ago, api, type Study } from "@/lib/api";

export default function Worklist() {
  const [studies, setStudies] = useState<Study[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const [filter, setFilter] = useState<"all" | "review first" | "routine">("all");
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    api.studies().then((s) => { setStudies(s); setError(""); }).catch((e) => setError(e.message));
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [load]);

  async function upload(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true);
    setError("");
    try {
      for (const f of Array.from(files)) await api.upload(f);
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  }

  const rows = (studies || []).filter((s) => filter === "all" || s.triage?.priority === filter);
  const urgent = (studies || []).filter((s) => s.triage?.priority === "review first").length;
  const pending = (studies || []).filter((s) => s.status === "queued" || s.status === "running").length;

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-semibold text-accent">Chest X-ray triage</p>
          <h1 className="mt-1 text-[40px] font-semibold leading-tight tracking-[-0.03em]">Worklist</h1>
          <p className="mt-1 text-[17px] text-ink-2">
            AI suggests which studies to read first. A clinician reads every study and makes every decision.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => input.current?.click()} disabled={busy}>
          {busy ? "Uploading…" : "Import X-ray"}
        </button>
        <input
          ref={input}
          type="file"
          accept=".dcm,.dicom,image/png,image/jpeg,application/dicom"
          multiple
          hidden
          onChange={(e) => upload(e.target.files)}
        />
      </div>

      <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-3">
        {[
          ["Studies", studies?.length ?? "–"],
          ["Review first", urgent],
          ["Analyzing", pending],
        ].map(([k, v]) => (
          <div key={k as string} className="card px-5 py-4">
            <div className="text-xs text-ink-3">{k}</div>
            <div className="mt-1 text-[28px] font-semibold tracking-tight tabular-nums">{v}</div>
          </div>
        ))}
      </div>

      <div
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files); }}
        className={`mt-4 rounded-[20px] border-2 border-dashed px-6 py-5 text-center text-sm transition ${
          drag ? "border-accent bg-accent-soft text-accent" : "border-line text-ink-3"
        }`}
      >
        Drop DICOM, PNG or JPEG chest X-rays here. Use de-identified images only. Studies sent to the
        Orthanc PACS (DICOM port 4242) appear here automatically.
      </div>

      {error && <div className="mt-4 rounded-2xl bg-red-soft px-4 py-3 text-sm text-red">{error}</div>}

      <div className="card mt-6 overflow-hidden">
        <div className="flex items-center gap-1 border-b border-line px-4 py-2.5 text-[13px]">
          {(["all", "review first", "routine"] as const).map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              className={`rounded-full px-3 py-1 capitalize ${filter === f ? "bg-ink text-card" : "text-ink-2 hover:bg-line"}`}
            >
              {f}
            </button>
          ))}
        </div>
        {studies === null ? (
          <div className="p-10 text-center text-ink-3">Loading…</div>
        ) : rows.length === 0 ? (
          <div className="p-12 text-center">
            <div className="text-lg font-semibold">No studies yet</div>
            <div className="mt-1 text-sm text-ink-3">Import a chest X-ray to start.</div>
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-ink-3">
                <th className="px-5 py-2.5 font-medium">Suggested priority</th>
                <th className="px-3 py-2.5 font-medium">Study</th>
                <th className="px-3 py-2.5 font-medium">TB head</th>
                <th className="hidden px-3 py-2.5 font-medium md:table-cell">Why</th>
                <th className="hidden px-3 py-2.5 font-medium sm:table-cell">Report</th>
                <th className="px-5 py-2.5 text-right font-medium">Received</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((s) => (
                <tr key={s.id} className="border-t border-line transition hover:bg-[color-mix(in_srgb,var(--accent)_4%,transparent)]">
                  <td className="px-5 py-3.5"><Priority triage={s.triage} status={s.status} /></td>
                  <td className="px-3 py-3.5">
                    <Link href={`/studies/${s.id}`} className="font-medium hover:text-accent">{s.label}</Link>
                    <div className="text-xs text-ink-3">{s.id} · {s.source === "pacs" ? "From PACS" : "Uploaded"}</div>
                  </td>
                  <td className="px-3 py-3.5 tabular-nums">
                    {s.tb ? (
                      <span className={s.tb.flag ? "font-semibold text-red" : "text-ink-2"}>
                        {s.tb.score.toFixed(2)}
                      </span>
                    ) : <span className="text-ink-3">–</span>}
                  </td>
                  <td className="hidden max-w-[360px] truncate px-3 py-3.5 text-ink-2 md:table-cell">
                    {s.triage?.reasons?.join(" · ") || "–"}
                  </td>
                  <td className="hidden px-3 py-3.5 capitalize text-ink-2 sm:table-cell">{s.report_status || "–"}</td>
                  <td className="px-5 py-3.5 text-right text-ink-3">{ago(s.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
