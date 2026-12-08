"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ago, api, type FollowUp } from "@/lib/api";
import { useMe } from "@/lib/me";

const TABS = [
  ["suggested", "To accept"],
  ["open", "In progress"],
  ["done", "Done"],
  ["dismissed", "Dismissed"],
] as const;
const URGENCY: Record<string, string> = { urgent: "bg-red-soft text-red", soon: "bg-orange-soft text-orange", routine: "bg-line text-ink-2" };

export default function Track() {
  const [rows, setRows] = useState<FollowUp[] | null>(null);
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("suggested");
  const [owner, setOwner] = useState("");
  const [result, setResult] = useState<Record<string, string>>({});
  const [err, setErr] = useState("");
  const me = useMe();
  const actor = me.email || owner;

  const load = useCallback(() => api.followups().then(setRows).catch((e) => setErr(e.message)), []);
  useEffect(() => {
    load();
    try {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time restore from browser storage
      setOwner(localStorage.getItem("careplix.track.owner") || "");
    } catch {}
  }, [load]);

  async function act(f: FollowUp, status: string) {
    setErr("");
    try {
      localStorage.setItem("careplix.track.owner", owner);
    } catch {}
    try {
      await api.updateFollowup(f.id, { status, owner: actor, result: result[f.id] || "" });
      load();
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  const all = rows || [];
  const list = all.filter((f) => f.status === tab);
  const overdue = all.filter((f) => f.overdue).length;
  const urgent = all.filter((f) => f.urgency === "urgent" && (f.status === "suggested" || f.status === "open")).length;

  return (
    <div>
      <p className="text-sm font-semibold text-accent">Step 4 · Track</p>
      <h1 className="mt-1 text-[40px] font-semibold leading-tight tracking-[-0.03em]">Follow-ups</h1>
      <p className="mt-1 text-[17px] text-ink-2">
        The next action each result calls for, from published rules. Nothing happens until a named person accepts it.
      </p>

      <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[["Open actions", all.filter((f) => f.status === "suggested" || f.status === "open").length], ["Urgent", urgent],
          ["Overdue", overdue], ["Completed", all.filter((f) => f.status === "done").length]].map(([k, v]) => (
          <div key={k as string} className="card px-5 py-4">
            <div className="text-xs text-ink-3">{k}</div>
            <div className={`mt-1 text-[28px] font-semibold tracking-tight tabular-nums ${k === "Urgent" && v ? "text-red" : ""}`}>{rows ? v : "–"}</div>
          </div>
        ))}
      </div>

      <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
        <div className="flex gap-1">
          {TABS.map(([k, label]) => (
            <button key={k} onClick={() => setTab(k)}
              className={`rounded-full px-3 py-1 text-[13px] ${tab === k ? "bg-ink text-card" : "text-ink-2 hover:bg-line"}`}>
              {label} <span className="tabular-nums opacity-70">{all.filter((f) => f.status === k).length}</span>
            </button>
          ))}
        </div>
        {me.email ? (
          <span className="text-sm text-ink-2">Acting as <span className="font-medium text-ink">{me.email}</span></span>
        ) : (
          <label className="text-sm text-ink-2">
            Your name{" "}
            <input value={owner} onChange={(e) => setOwner(e.target.value)} placeholder="required to act"
              className="ml-1 rounded-full bg-card px-3 py-1.5 text-sm shadow-sm outline-none" />
          </label>
        )}
      </div>
      {err && <div className="mt-3 rounded-2xl bg-red-soft p-3 text-sm text-red">{err}</div>}

      <div className="card mt-4 overflow-hidden">
        {rows && list.length === 0 && <div className="p-10 text-center text-ink-3">Nothing here.</div>}
        {list.map((f) => (
          <div key={f.id} className="flex flex-wrap items-start gap-4 border-b border-line px-5 py-4 last:border-0">
            <span className={`pill ${URGENCY[f.urgency]}`}>{f.urgency}</span>
            <div className="min-w-0 flex-1">
              <div className="text-[15px] font-medium">{f.title}</div>
              <div className="text-sm text-ink-2">{f.reason}</div>
              <div className="mt-0.5 text-xs text-ink-3">
                {f.source?.rule}
                {f.due_at && <> · due {new Date(f.due_at).toLocaleDateString()}{f.overdue && <span className="font-semibold text-red"> · overdue</span>}</>}
                {f.owner && <> · {f.owner}</>} · {ago(f.created_at)}
              </div>
              {f.result && <div className="mt-1 text-sm">Result: {f.result}</div>}
              <div className="mt-1 flex gap-3 text-xs">
                {f.study_id && <Link className="text-accent" href={`/studies/${f.study_id}`}>Study</Link>}
                {f.screening_id && <Link className="text-accent" href={`/screenings/${f.screening_id}`}>Screening</Link>}
              </div>
            </div>
            {(f.status === "suggested" || f.status === "open") && (
              <div className="flex flex-wrap items-center gap-2">
                {f.status === "open" && (
                  <input value={result[f.id] || ""} onChange={(e) => setResult({ ...result, [f.id]: e.target.value })}
                    placeholder="Result, e.g. Xpert MTB detected"
                    className="w-56 rounded-full bg-bg px-3 py-1.5 text-sm outline-none" />
                )}
                {f.status === "suggested" && <button className="btn btn-primary" disabled={!actor} onClick={() => act(f, "open")}>Accept</button>}
                {f.status === "open" && <button className="btn btn-primary" disabled={!actor} onClick={() => act(f, "done")}>Complete</button>}
                <button className="btn btn-quiet" disabled={!actor} onClick={() => act(f, "dismissed")}>Dismiss</button>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
