"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ago, api, type Screening } from "@/lib/api";

export default function Screenings() {
  const [rows, setRows] = useState<Screening[] | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    api.screenings().then(setRows).catch((e) => setErr(e.message));
  }, []);

  const all = rows || [];
  const xray = all.filter((s) => s.result?.decision === "xray");
  const done = xray.filter((s) => s.study_id);
  const coughs = all.filter((s) => s.cough);
  const stat: [string, string | number][] = [
    ["People screened", rows ? all.length : "–"],
    ["X-ray suggested", rows ? xray.length : "–"],
    ["X-ray done", rows ? `${done.length} of ${xray.length}` : "–"],
    ["Coughs recorded", rows ? coughs.length : "–"],
  ];

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-semibold text-accent">Programme</p>
          <h1 className="mt-1 text-[40px] font-semibold leading-tight tracking-[-0.03em]">Screenings</h1>
          <p className="mt-1 text-[17px] text-ink-2">Everyone screened, what was suggested, and whether the X-ray happened.</p>
        </div>
        <Link href="/screen" className="btn btn-primary">Screen a person</Link>
      </div>
      {err && <div className="mt-4 rounded-2xl bg-red-soft p-3 text-sm text-red">{err}</div>}
      <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {stat.map(([k, v]) => (
          <div key={k} className="card px-5 py-4">
            <div className="text-xs text-ink-3">{k}</div>
            <div className="mt-1 text-[28px] font-semibold tracking-tight tabular-nums">{v}</div>
          </div>
        ))}
      </div>
      <div className="card mt-6 overflow-hidden">
        {rows && !rows.length && <div className="p-10 text-center text-ink-3">No one screened yet.</div>}
        {all.map((s) => (
          <Link key={s.id} href={`/screenings/${s.id}`} className="flex items-center gap-4 border-b border-line px-5 py-3.5 last:border-0 hover:bg-bg">
            <span className={`pill ${s.result?.decision === "xray" ? "bg-accent-soft text-accent" : "bg-green-soft text-green"}`}>
              {s.result?.decision === "xray" ? "X-ray" : "No X-ray"}
            </span>
            <div className="min-w-0 flex-1">
              <div className="truncate text-[15px] font-medium">
                {s.person_ref || "Unnamed reference"} · {s.intake.age ?? "?"} {s.intake.sex ? s.intake.sex[0].toUpperCase() : ""}
              </div>
              <div className="truncate text-xs text-ink-3">{(s.result?.reasons || []).join(" · ")}</div>
            </div>
            <div className="hidden text-right text-xs text-ink-3 sm:block">
              <div>{s.site || "–"}</div>
              <div>{ago(s.created_at)}</div>
            </div>
            <span className={`pill ${s.study_id ? "bg-green-soft text-green" : "bg-line text-ink-2"}`}>{s.study_id ? "X-ray read" : s.cough ? "Coughs" : "Symptoms"}</span>
          </Link>
        ))}
      </div>
    </div>
  );
}
