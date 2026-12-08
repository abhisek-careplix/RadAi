"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { CoughSummary } from "@/components/screening";
import { Priority, Section } from "@/components/ui";
import { ago, api, type Json, type Screening } from "@/lib/api";

export default function ScreeningRecord() {
  const { id } = useParams<{ id: string }>();
  const [s, setS] = useState<Screening | null>(null);
  const [audit, setAudit] = useState<Json[]>([]);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const xray = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.screening(id).then(setS).catch((e) => setErr(e.message));
    api.screeningAudit(id).then(setAudit).catch(() => {});
  }, [id]);

  async function addXray(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true);
    try {
      setS(await api.screeningXray(id, files[0]));
      setAudit(await api.screeningAudit(id));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (err) return <div className="rounded-2xl bg-red-soft p-4 text-red">{err}</div>;
  if (!s) return <div className="p-10 text-center text-ink-3">Loading…</div>;
  const r = s.result;
  const st = s.study;

  return (
    <div className="mx-auto max-w-[760px]">
      <Link href="/screenings" className="text-sm text-accent">‹ Screenings</Link>
      <h1 className="mt-2 text-[34px] font-semibold tracking-[-0.03em]">{s.person_ref || "Screening"}</h1>
      <p className="text-[15px] text-ink-2">
        {s.intake.age ?? "?"} years · {s.intake.sex || "sex not recorded"} · {s.site || "no site"} · {s.collected_by || "unknown worker"} · {ago(s.created_at)}
      </p>

      <div className="card mt-6 p-6">
        <Section title="Step 1 · Screen" aside={`Engine ${r.audit?.engine_version ?? ""}`}>
          <div className={`rounded-2xl p-4 ${r.decision === "xray" ? "bg-accent-soft" : "bg-green-soft"}`}>
            <div className="text-[19px] font-semibold">{r.headline}</div>
            <ul className="mt-1 text-sm text-ink-2">{r.reasons.map((x) => <li key={x}>{x}</li>)}</ul>
            <p className="mt-2 text-sm text-ink-2">{r.advice}</p>
          </div>
          <CoughSummary s={s} />
          {s.has_audio && (
            <audio className="mt-3 w-full" controls preload="none" src={`/api/screenings/${s.id}/cough-audio`} />
          )}
          {r.notes.length > 0 && <ul className="mt-3 space-y-1 text-xs text-ink-3">{r.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
        </Section>

        <Section title="Step 2 · Chest X-ray">
          {st ? (
            <Link href={`/studies/${st.id}`} className="flex items-center justify-between rounded-2xl bg-bg p-4 hover:bg-line">
              <div>
                <div className="font-medium">{st.label}</div>
                <div className="text-xs text-ink-3">{ago(st.created_at)} · {st.tb ? `TB score ${st.tb.score.toFixed(2)} (${st.tb.call})` : "reading…"}</div>
              </div>
              <Priority triage={st.triage} status={st.status} />
            </Link>
          ) : (
            <div className="rounded-2xl bg-bg p-4 text-sm text-ink-2">
              {r.decision === "xray" ? "X-ray suggested and not done yet." : "No X-ray suggested."}
              <button className="btn btn-quiet ml-3" disabled={busy} onClick={() => xray.current?.click()}>
                {busy ? "Uploading…" : "Add X-ray"}
              </button>
              <input ref={xray} type="file" hidden accept=".dcm,.dicom,image/png,image/jpeg,application/dicom" onChange={(e) => addXray(e.target.files)} />
            </div>
          )}
        </Section>

        <Section title="Answers recorded">
          <div className="grid grid-cols-2 gap-2 text-sm">
            <div className="rounded-2xl bg-bg p-3">
              <div className="text-xs text-ink-3">Symptoms</div>
              <div className="mt-1">{r.symptoms_present.length ? r.symptoms_present.join(", ") : "None"}</div>
              {s.intake.symptoms.cough_weeks ? <div className="text-xs text-ink-3">Cough {String(s.intake.symptoms.cough_weeks)} weeks</div> : null}
            </div>
            <div className="rounded-2xl bg-bg p-3">
              <div className="text-xs text-ink-3">Risk groups</div>
              <div className="mt-1">{r.risk_groups.length ? r.risk_groups.join(", ") : "None"}</div>
            </div>
          </div>
        </Section>

        <Section title="Audit log">
          <ul className="space-y-1.5 text-xs">
            {audit.map((e, i) => (
              <li key={i} className="flex gap-3">
                <span className="w-36 shrink-0 tabular-nums text-ink-3">{new Date(e.at).toLocaleString()}</span>
                <span className="font-medium">{String(e.kind).replace(/_/g, " ")}</span>
                <span className="truncate text-ink-3">{e.actor}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-ink-3">Rules: {r.audit?.rules}</p>
        </Section>
      </div>
    </div>
  );
}
