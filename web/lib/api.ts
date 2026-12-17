// Loosely typed server JSON (status and accuracy documents evolve with the backend).
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Json = Record<string, any>;

export type EngineState = { state: string; detail?: string; seconds?: number; role?: string; task?: string };
export type Score = { name: string; score: number; source?: string; validated?: boolean; model?: string };
export type Region = { box: [number, number, number, number]; label: string; kind?: string; zone?: string };
export type GateInfo = {
  model: string; name: string; task: string; status: "production" | "shadow"; tier: string;
  licence_gate: { passed: boolean; reasons: string[] };
  performance_gate: { passed: boolean; reasons: string[] };
  metrics: Record<string, number>;
};

export type TB = {
  score: number; threshold: number; flag: boolean; call: "positive" | "negative" | "indeterminate" | "unavailable";
  band?: number; margin?: number;
  /** customer view: the product name only. The rest is model information (internal view only). */
  product?: string;
  operating_point?: string; metrics?: Record<string, unknown>; trained_on?: string; version?: string;
  model?: string; name?: string; validated?: boolean; gates?: GateInfo;
};

export type ShadowTB = { model: string; name: string; score: number; threshold: number; flag: boolean; status: string; gates: GateInfo };

export type SecondOpinion = {
  is_chest_xray: boolean; projection: string; image_quality: string; quality_notes: string;
  tb_likelihood: number; abnormal: boolean; observed_findings: string[]; model: string;
};

export type Measured = { auc?: number; auc_ci?: [number, number]; n?: number; sensitivity?: number; specificity?: number; threshold?: number; coverage?: string } | null;
export type PanelRead = { status: string; name: string; tb_likelihood?: number; abnormal?: boolean; key_finding?: string; seconds?: number; detail?: string; measured?: Measured };

/** Priority as served: clinical reasons, governance notes apart, and whether a gate-cleared model flagged a
 * time-critical finding (those studies are read first of all). */
export type Triage = { priority: string; reasons: string[]; notes?: string[]; critical?: boolean };

export type ModuleFinding = {
  name: string; score: number; threshold: number; flag: boolean; model?: string; version?: string; validated?: boolean;
  detail?: string; location?: string; diameter_mm?: number; volume_ml?: number; task?: string; urgency?: string;
  /** CT: the slice the finding sits on (feet to head) and its box in mm from the volume corner, z0 y0 x0 z1 y1 x1 */
  slice?: number; box_zyx_mm?: number[];
  gates?: { validated: boolean; performance_gate: boolean; licence_gate: boolean; reasons: string[]; name?: string };
};

export type Result = {
  module?: string;
  findings?: ModuleFinding[];
  measurements?: Record<string, { value: number; unit?: string; model?: string; detail?: string }>;
  notes?: string[];
  evidence?: { slice: number; kind: string; label: string }[];
  series?: Json & { spacing_mm?: number[]; shape?: number[] };
  // Fields marked "internal" are model information: the API leaves them out for a customer.
  mode?: string; engine_version?: string; validated_for_clinical_use?: boolean; // internal
  quality: { status: string; reason: string; projection?: string; image_quality?: string };
  second_opinion?: SecondOpinion | null; // internal
  tb: TB | null;
  tb_shadow?: ShadowTB[]; // internal
  disagreements?: { source: string; escalates: boolean; detail: string }[]; // internal
  triage: Triage;
  regions: Region[];
  heatmap_source?: string | null;
  observations?: Score[]; // internal
  xraydar_urgency?: string; // internal
  verified?: Json;
  report_parts: { findings?: string; impression?: string; patient_summary?: string; model?: string } | null;
  unsupported: { sentence: string; concept: string }[];
  report: string;
  engines?: Record<string, EngineState & { version?: string }>; // internal
  audit?: Json; // internal
  panel?: Record<string, PanelRead>; // internal
  pacs_writeback?: boolean | string; // internal
  image: { width: number; height: number };
};

export type Analysis = {
  id: string;
  status: "queued" | "running" | "completed" | "failed";
  created_at: string;
  finished_at: string | null;
  error: string;
  result: Result | null;
  has_heatmap: boolean;
};

export type Study = {
  id: string;
  label: string;
  modality: string;
  source: string;
  module?: string;
  flagged?: string[];
  created_at: string;
  study_instance_uid: string;
  ohif_url: string;
  status: string;
  triage: Triage | null;
  tb: TB | null;
  report_status: string | null;
  /** the last person to save or sign the report ("" for the AI draft) */
  report_by?: string;
  /** when a critical result was last passed on to the care team */
  communicated_at?: string | null;
  /** removed from the worklist (hidden, never deleted) and why */
  archived_at?: string | null;
  archive_reason?: string;
  analysis?: Analysis | null;
  report?: Report | null;
  /** detail only */
  context?: DicomContext;
  priors?: Prior[];
  feedback?: Verdict[];
  communications?: Communication[];
  /** Phase 2: only when community screening is switched on */
  screening?: Screening | null;
};

export type Addendum = { text: string; by: string; at: string };
export type Report = {
  text: string; status: string; reviewer: string; updated_at: string; signed_at?: string | null; addenda?: Addendum[];
  /** ai: the text started from the AI draft; template; manual */
  source?: string;
};
/** From the DICOM header; any field may be empty for de-identified data. */
export type DicomContext = {
  age?: string; sex?: string; study_date?: string; description?: string; body_part?: string; view?: string;
  history?: string; accession?: string;
};
export type Prior = Study & { study_date: string };
/** A reader's verdict on one AI output: item is "priority" or the finding's name. */
export type Verdict = { item: string; verdict: "agree" | "disagree"; note: string; reader: string; at: string };
export type Communication = { at: string; by: string; to: string; role: string; method: string; note: string };
export type FeedbackSummary = {
  modules: Record<string, { agree: number; disagree: number; studies: number; readers: number }>;
  items: { module: string; item: string; agree: number; disagree: number }[];
};

export type Intake = {
  age: number | null; sex: string; consent: boolean;
  symptoms: Record<string, boolean | number | null>;
  risks: Record<string, boolean>;
};

export type CoughModel = {
  name: string; status?: string; score?: number; threshold?: number; flag?: boolean; state?: string; detail?: string;
  performance_gate?: boolean; licence_gate?: boolean; version?: string;
};

export type Cough = {
  quality: { duration_s: number; coughs: number; snr_db: number; ok: boolean; reasons: string[] };
  embedding: { state: string; detail?: string; coughs?: number; seconds?: number; model?: string } | null;
  models: Record<string, CoughModel>;
  primary?: string | null;
  counts_in_decision?: boolean;
  gate_reasons?: string[];
  audio_sha256: string;
};

export type ScreenResult = {
  decision: "xray" | "no_xray"; headline: string; reasons: string[]; advice: string;
  priority: string | null; cough_flag: boolean | null; notes: string[];
  symptoms_present: string[]; risk_groups: string[]; suggestion_only: boolean; audit: Json;
};

export type Screening = {
  id: string; created_at: string; updated_at: string; site: string; person_ref: string; collected_by: string;
  intake: Intake; cough: Cough | null; result: ScreenResult; study_id: string | null; has_audio: boolean;
  study?: Study | null;
};

export type FollowUp = {
  id: string; kind: string; title: string; reason: string; urgency: "urgent" | "soon" | "routine";
  status: "suggested" | "open" | "done" | "dismissed"; owner: string; result: string;
  study_id: string | null; screening_id: string | null; source: Json; created_at: string; due_at: string | null; overdue: boolean;
};

export const MODULES: Record<string, string> = {
  chest_xray: "Chest X-ray", msk_xray: "Bone X-ray", head_ct: "Head CT", chest_ct: "Chest CT",
};

export type ScreeningIn = Intake & { site: string; person_ref: string; collected_by: string };

export type Interview = {
  language: string; english_summary: string; cough: boolean | null; cough_weeks: number | null;
  fever: boolean | null; night_sweats: boolean | null; weight_loss: boolean | null; haemoptysis: boolean | null;
  contact: boolean | null; prior_tb: boolean | null; ask_again: string[]; model: string;
};

async function j<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let detail = `${r.status}`;
    try {
      const body = await r.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {}
    throw new Error(detail);
  }
  return r.json();
}

const json = (method: string, body: unknown): RequestInit =>
  ({ method, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

/** The customer's "About the AI" page: one card per product, in clinical words. */
export type About = {
  use: string;
  products: { id: string; name: string; kind: string; exam: string; intended_use: string; output?: string;
    performance?: string[]; limitations?: string[] }[];
};

export const api = {
  about: () => fetch("/api/about", { cache: "no-store" }).then(j<About>),
  studies: (removed = false) => fetch(`/api/studies${removed ? "?archived=true" : ""}`, { cache: "no-store" }).then(j<Study[]>),
  study: (id: string) => fetch(`/api/studies/${id}`, { cache: "no-store" }).then(j<Study>),
  status: () => fetch("/api/status", { cache: "no-store" }).then(j<Json>),
  registry: () => fetch("/api/registry", { cache: "no-store" }).then(j<Json>),
  audit: (id: string) => fetch(`/api/studies/${id}/audit`, { cache: "no-store" }).then(j<Json[]>),
  panel: () => fetch("/api/panel", { cache: "no-store" }).then(j<{ readers: { id: string; name: string; measured: Measured }[]; measured: Record<string, Measured> }>),
  runPanel: (id: string, reader: string) => fetch(`/api/studies/${id}/panel/${reader}`, { method: "POST" }).then(j<Json>),
  accuracy: () => fetch("/api/accuracy", { cache: "no-store" }).then(j<Json>),
  upload: (file: File, module = "") => {
    const fd = new FormData();
    fd.append("file", file);
    if (module) fd.append("module", module);
    return fetch("/api/studies", { method: "POST", body: fd }).then(j<Study>);
  },
  followups: (status = "") => fetch(`/api/followups${status ? `?status=${status}` : ""}`, { cache: "no-store" }).then(j<FollowUp[]>),
  updateFollowup: (id: string, body: { status: string; owner: string; result?: string }) =>
    fetch(`/api/followups/${id}`, { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })
      .then(j<FollowUp>),
  screenings: () => fetch("/api/screenings", { cache: "no-store" }).then(j<Screening[]>),
  screening: (id: string) => fetch(`/api/screenings/${id}`, { cache: "no-store" }).then(j<Screening>),
  screeningAudit: (id: string) => fetch(`/api/screenings/${id}/audit`, { cache: "no-store" }).then(j<Json[]>),
  createScreening: (body: ScreeningIn) =>
    fetch("/api/screenings", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })
      .then(j<Screening>),
  updateScreening: (id: string, body: ScreeningIn) =>
    fetch(`/api/screenings/${id}`, { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(body) })
      .then(j<Screening>),
  cough: (id: string, blob: Blob, name: string) => {
    const fd = new FormData();
    fd.append("file", blob, name);
    return fetch(`/api/screenings/${id}/cough`, { method: "POST", body: fd }).then(j<Screening>);
  },
  interview: (blob: Blob, name: string) => {
    const fd = new FormData();
    fd.append("file", blob, name);
    return fetch("/api/screenings/interview", { method: "POST", body: fd }).then(j<Interview>);
  },
  screeningXray: (id: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return fetch(`/api/screenings/${id}/xray`, { method: "POST", body: fd }).then(j<Screening>);
  },
  addendum: (id: string, body: { text: string; by?: string }) =>
    fetch(`/api/studies/${id}/report/addenda`, json("POST", body)).then(j<Study>),
  feedback: (id: string, body: { item: string; verdict: "agree" | "disagree" | ""; note?: string; reader?: string }) =>
    fetch(`/api/studies/${id}/feedback`, json("PUT", body)).then(j<{ feedback: Verdict[] }>),
  feedbackSummary: () => fetch("/api/feedback", { cache: "no-store" }).then(j<FeedbackSummary>),
  communicate: (id: string, body: { to: string; role: string; method: string; note: string; by?: string }) =>
    fetch(`/api/studies/${id}/communications`, json("POST", body)).then(j<{ communications: Communication[] }>),
  recommendFollowup: (body: { study_id: string; title: string; reason: string; urgency: string; due_days: number; owner?: string }) =>
    fetch("/api/followups", json("POST", body)).then(j<FollowUp>),
  reanalyze: (id: string) => fetch(`/api/studies/${id}/analyze`, { method: "POST" }).then(j<Analysis>),
  archive: (id: string, reason: string) => fetch(`/api/studies/${id}/archive`, json("POST", { reason })).then(j<Study>),
  restore: (id: string) => fetch(`/api/studies/${id}/restore`, { method: "POST" }).then(j<Study>),
  saveReport: (id: string, body: { text: string; status: string; reviewer: string; source?: string }) =>
    fetch(`/api/studies/${id}/report`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }).then(j<Study>),
};

export const pct = (v: number, d = 0) => `${(v * 100).toFixed(d)}%`;

export function ago(iso: string) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}
