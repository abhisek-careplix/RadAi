"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { LevelMeter, type Recording, useRecorder } from "@/components/recorder";
import { CoughSummary } from "@/components/screening";
import { api, type Interview, type Screening, type ScreeningIn } from "@/lib/api";
import { useMe } from "@/lib/me";

const SYMPTOMS: [string, string][] = [
  ["cough", "Cough"], ["fever", "Fever"], ["night_sweats", "Night sweats"], ["weight_loss", "Weight loss"],
  ["haemoptysis", "Coughing blood"],
];
const RISKS: [string, string][] = [
  ["contact", "Lives with someone who has TB"], ["prior_tb", "Treated for TB before"], ["hiv", "Living with HIV"],
  ["diabetes", "Diabetes"], ["undernourished", "Undernourished"], ["smoker", "Smokes"], ["silica", "Mining or silica dust"],
];
const STEPS = ["Person", "Symptoms", "Coughs", "Result"];

function Toggle({ label, on, onChange, hint }: { label: string; on: boolean; onChange: (v: boolean) => void; hint?: boolean }) {
  return (
    <button
      type="button"
      onClick={() => onChange(!on)}
      className={`flex w-full items-center justify-between rounded-2xl px-4 py-3.5 text-left text-[15px] transition ${on ? "bg-accent text-white" : "bg-bg"} ${hint ? "ring-2 ring-orange" : ""}`}
      aria-pressed={on}
    >
      {label}
      <span className={`ml-3 grid h-6 w-6 shrink-0 place-items-center rounded-full ${on ? "bg-white/25" : "bg-line"}`}>{on ? "✓" : ""}</span>
    </button>
  );
}

export default function ScreenPage() {
  const router = useRouter();
  const [step, setStep] = useState(0);
  const [form, setForm] = useState<ScreeningIn>({
    site: "", person_ref: "", collected_by: "", age: null, sex: "", consent: false, symptoms: {}, risks: {},
  });
  const [sc, setSc] = useState<Screening | null>(null);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [heard, setHeard] = useState<Interview | null>(null);
  const voice = useRecorder(60, onVoice);
  const cough = useRecorder(10, onCough);
  const xray = useRef<HTMLInputElement>(null);

  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem("careplix.screen.worker") || "{}");
      // eslint-disable-next-line react-hooks/set-state-in-effect -- one-time restore from browser storage
      setForm((f) => ({ ...f, site: saved.site || "", collected_by: saved.collected_by || "" }));
    } catch {}
  }, []);

  const me = useMe();
  useEffect(() => {
    // the signed-in CarePlix account is the default health worker for this screening
    // eslint-disable-next-line react-hooks/set-state-in-effect -- sync once from the sign-in
    if (me.email) setForm((f) => (f.collected_by ? f : { ...f, collected_by: me.email! }));
  }, [me.email]);

  const set = (patch: Partial<ScreeningIn>) => setForm((f) => ({ ...f, ...patch }));
  const sym = (k: string, v: boolean | number | null) => set({ symptoms: { ...form.symptoms, [k]: v } });
  const risk = (k: string, v: boolean) => set({ risks: { ...form.risks, [k]: v } });

  async function run<T>(label: string, fn: () => Promise<T>): Promise<T | undefined> {
    setBusy(label);
    setErr("");
    try {
      return await fn();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  // Spoken answers -> form (the health worker confirms every field).
  async function onVoice(r: Recording) {
    const h = await run("Listening to the answers…", () => api.interview(r.blob, r.name));
    voice.reset();
    if (!h) return;
    setHeard(h);
    setForm((f) => {
      const s = { ...f.symptoms };
      for (const k of ["cough", "fever", "night_sweats", "weight_loss", "haemoptysis"] as const) if (h[k] !== null) s[k] = h[k];
      if (h.cough_weeks !== null) s.cough_weeks = h.cough_weeks;
      const rk = { ...f.risks };
      if (h.contact !== null) rk.contact = h.contact;
      if (h.prior_tb !== null) rk.prior_tb = h.prior_tb;
      return { ...f, symptoms: s, risks: rk };
    });
  }

  // Coughs -> HeAR -> updated suggestion.
  async function onCough(r: Recording) {
    if (!sc) return;
    const s = await run("Analysing the coughs…", () => api.cough(sc.id, r.blob, r.name));
    if (s) setSc(s);
  }

  async function saveIntake() {
    try {
      localStorage.setItem("careplix.screen.worker", JSON.stringify({ site: form.site, collected_by: form.collected_by }));
    } catch {}
    const s = await run("Saving…", () => (sc ? api.updateScreening(sc.id, form) : api.createScreening(form)));
    if (s) {
      setSc(s);
      setStep(2);
    }
  }

  async function addXray(files: FileList | null) {
    if (!files?.length || !sc) return;
    const s = await run("Uploading the X-ray…", () => api.screeningXray(sc.id, files[0]));
    if (s?.study_id) router.push(`/studies/${s.study_id}`);
  }

  const res = sc?.result;
  const q = sc?.cough?.quality;
  const canStart = form.consent && form.age !== null && !!form.sex;

  return (
    <div className="mx-auto max-w-[560px]">
      <p className="text-sm font-semibold text-accent">Step 1 · Screen</p>
      <h1 className="mt-1 text-[34px] font-semibold leading-tight tracking-[-0.03em]">Who needs an X-ray?</h1>
      <p className="mt-1 text-[15px] text-ink-2">About a minute per person. The app suggests; you decide.</p>

      <ol className="mt-5 flex gap-1.5" aria-label="Progress">
        {STEPS.map((s, i) => (
          <li key={s} className="flex-1">
            <div className={`h-1 rounded-full ${i <= step ? "bg-accent" : "bg-line"}`} />
            <div className={`mt-1.5 text-xs ${i === step ? "font-semibold text-ink" : "text-ink-3"}`}>{s}</div>
          </li>
        ))}
      </ol>

      {err && <div className="mt-4 rounded-2xl bg-red-soft p-3 text-sm text-red">{err}</div>}

      <div className="card mt-5 p-5">
        {step === 0 && (
          <div className="space-y-4">
            <label className="block text-sm">
              <span className="text-ink-2">Person reference (no names)</span>
              <input className="mt-1 w-full rounded-xl bg-bg px-3 py-2.5 text-[15px] outline-none" value={form.person_ref}
                placeholder="e.g. NTEP or camp number" onChange={(e) => set({ person_ref: e.target.value })} />
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label className="block text-sm">
                <span className="text-ink-2">Age</span>
                <input className="mt-1 w-full rounded-xl bg-bg px-3 py-2.5 text-[15px] outline-none" inputMode="numeric"
                  value={form.age ?? ""} onChange={(e) => set({ age: e.target.value === "" ? null : Math.max(0, Math.min(120, Number(e.target.value) || 0)) })} />
              </label>
              <div className="text-sm">
                <span className="text-ink-2">Sex</span>
                <div className="mt-1 flex rounded-xl bg-bg p-1">
                  {["female", "male", "other"].map((x) => (
                    <button key={x} type="button" onClick={() => set({ sex: x })}
                      className={`flex-1 rounded-lg py-1.5 text-[14px] capitalize ${form.sex === x ? "bg-card font-semibold shadow-sm" : "text-ink-2"}`}>{x}</button>
                  ))}
                </div>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <label className="block text-sm">
                <span className="text-ink-2">Site</span>
                <input className="mt-1 w-full rounded-xl bg-bg px-3 py-2.5 text-[15px] outline-none" value={form.site}
                  onChange={(e) => set({ site: e.target.value })} />
              </label>
              <label className="block text-sm">
                <span className="text-ink-2">Health worker</span>
                <input className="mt-1 w-full rounded-xl bg-bg px-3 py-2.5 text-[15px] outline-none" value={form.collected_by}
                  onChange={(e) => set({ collected_by: e.target.value })} />
              </label>
            </div>
            <Toggle label="The person agreed to screening and to recording their coughs" on={form.consent} onChange={(v) => set({ consent: v })} />
            <p className="text-xs text-ink-3">Sandbox: use demonstration data only, not real patients.</p>
            <button className="btn btn-primary w-full justify-center py-3" disabled={!canStart} onClick={() => setStep(1)}>Continue</button>
          </div>
        )}

        {step === 1 && (
          <div>
            <div className="rounded-2xl bg-accent-soft p-4">
              <div className="text-[15px] font-semibold">Answer by voice</div>
              <p className="mt-0.5 text-sm text-ink-2">
                Ask about cough, fever, night sweats, weight loss, blood in sputum and TB at home. The person answers in their own language; you confirm.
              </p>
              {voice.state === "recording" ? (
                <div className="mt-3">
                  <LevelMeter level={voice.level} active />
                  <button className="btn btn-primary mt-2 w-full justify-center" onClick={voice.stop}>Stop · {Math.floor(voice.elapsed)}s</button>
                </div>
              ) : (
                <button className="btn btn-quiet mt-3 w-full justify-center bg-card" disabled={!!busy} onClick={voice.start}>
                  {busy.startsWith("Listening") ? busy : "Record the answers"}
                </button>
              )}
              {voice.error && <p className="mt-2 text-sm text-red">{voice.error}</p>}
              {heard && (
                <div className="mt-3 text-sm">
                  <span className="pill bg-card text-ink-2">{heard.language}</span>
                  <p className="mt-1.5 text-ink-2">{heard.english_summary}</p>
                  {heard.ask_again.length > 0 && <p className="mt-1 text-orange">Ask again: {heard.ask_again.join(", ")}</p>}
                </div>
              )}
            </div>

            <h3 className="mt-5 text-[13px] font-semibold uppercase tracking-wide text-ink-3">Symptoms now</h3>
            <div className="mt-2 space-y-2">
              {SYMPTOMS.map(([k, label]) => (
                <div key={k}>
                  <Toggle label={label} on={!!form.symptoms[k]} onChange={(v) => sym(k, v)}
                    hint={!!heard?.ask_again.some((a) => a.toLowerCase().includes(label.toLowerCase().split(" ")[0]))} />
                  {k === "cough" && form.symptoms.cough && (
                    <div className="mt-2 flex items-center justify-between rounded-2xl bg-bg px-4 py-2.5 text-[15px]">
                      <span className="text-ink-2">Weeks of cough</span>
                      <span className="flex items-center gap-3">
                        <button className="h-8 w-8 rounded-full bg-card text-lg" onClick={() => sym("cough_weeks", Math.max(0, Number(form.symptoms.cough_weeks || 0) - 1))}>−</button>
                        <span className="w-6 text-center tabular-nums font-semibold">{Number(form.symptoms.cough_weeks || 0)}</span>
                        <button className="h-8 w-8 rounded-full bg-card text-lg" onClick={() => sym("cough_weeks", Number(form.symptoms.cough_weeks || 0) + 1)}>+</button>
                      </span>
                    </div>
                  )}
                </div>
              ))}
            </div>
            <h3 className="mt-5 text-[13px] font-semibold uppercase tracking-wide text-ink-3">Risk groups</h3>
            <div className="mt-2 space-y-2">
              {RISKS.map(([k, label]) => <Toggle key={k} label={label} on={!!form.risks[k]} onChange={(v) => risk(k, v)} />)}
            </div>
            <div className="mt-5 flex gap-2">
              <button className="btn btn-quiet flex-1 justify-center py-3" onClick={() => setStep(0)}>Back</button>
              <button className="btn btn-primary flex-[2] justify-center py-3" disabled={!!busy} onClick={saveIntake}>
                {busy === "Saving…" ? busy : "Continue"}
              </button>
            </div>
          </div>
        )}

        {step === 2 && (
          <div className="text-center">
            <div className="text-[17px] font-semibold">Record five coughs</div>
            <p className="mx-auto mt-1 max-w-[380px] text-sm text-ink-2">
              Somewhere quiet. Hold the phone about 30 cm from the mouth and ask for five strong coughs, one breath apart.
            </p>
            <div className="mt-5">
              <LevelMeter level={cough.level} active={cough.state === "recording"} />
            </div>
            {cough.state === "recording" ? (
              <button className="btn btn-primary mt-4 w-full justify-center py-3" onClick={cough.stop}>
                Stop · {Math.max(0, 10 - Math.floor(cough.elapsed))}s left
              </button>
            ) : (
              <button className="btn btn-primary mt-4 w-full justify-center py-3" disabled={!!busy} onClick={cough.start}>
                {busy || (q ? "Record again" : "Start recording")}
              </button>
            )}
            {cough.error && <p className="mt-2 text-sm text-red">{cough.error}</p>}
            {q && !busy && (
              <div className={`mt-4 rounded-2xl p-3 text-left text-sm ${q.ok ? "bg-green-soft" : "bg-orange-soft"}`}>
                <div className="font-semibold">{q.ok ? `${q.coughs} coughs heard` : "Please record again"}</div>
                {q.reasons.map((r) => <div key={r} className="text-ink-2">{r}</div>)}
              </div>
            )}
            <div className="mt-5 flex gap-2">
              <button className="btn btn-quiet flex-1 justify-center py-3" onClick={() => setStep(1)}>Back</button>
              <button className="btn btn-primary flex-[2] justify-center py-3" disabled={!!busy || cough.state === "recording"} onClick={() => setStep(3)}>
                {q ? "See result" : "Skip coughs"}
              </button>
            </div>
          </div>
        )}

        {step === 3 && res && sc && (
          <div>
            <div className={`rounded-2xl p-5 ${res.decision === "xray" ? "bg-accent text-white" : "bg-green-soft"}`}>
              <div className="text-[24px] font-semibold tracking-tight">{res.headline}</div>
              <ul className={`mt-1.5 space-y-0.5 text-[15px] ${res.decision === "xray" ? "text-white/85" : "text-ink-2"}`}>
                {res.reasons.map((r) => <li key={r}>{r}</li>)}
              </ul>
              <p className={`mt-3 text-sm ${res.decision === "xray" ? "text-white/85" : "text-ink-2"}`}>{res.advice}</p>
            </div>
            <CoughSummary s={sc} />
            {res.notes.length > 0 && (
              <ul className="mt-3 space-y-1 text-xs text-ink-3">{res.notes.map((n) => <li key={n}>{n}</li>)}</ul>
            )}
            <p className="mt-3 text-xs text-ink-3">A suggestion from published WHO rules and the CarePlix Engine. The health worker decides.</p>
            <div className="mt-5 grid gap-2">
              {res.decision === "xray" && (
                <button className="btn btn-primary justify-center py-3" disabled={!!busy} onClick={() => xray.current?.click()}>
                  {busy.startsWith("Uploading") ? busy : "Add the chest X-ray"}
                </button>
              )}
              <input ref={xray} type="file" hidden accept=".dcm,.dicom,image/png,image/jpeg,application/dicom" onChange={(e) => addXray(e.target.files)} />
              <Link href={`/screenings/${sc.id}`} className="btn btn-quiet justify-center py-3">Open the record</Link>
              <button className="btn justify-center py-3 text-accent" onClick={() => { setSc(null); setHeard(null); cough.reset(); setForm((f) => ({ ...f, person_ref: "", age: null, sex: "", consent: false, symptoms: {}, risks: {} })); setStep(0); }}>
                Screen the next person
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
