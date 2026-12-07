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
  operating_point: string; band?: number; margin?: number;
  metrics: Record<string, unknown>; trained_on: string; version: string;
  model?: string; name?: string; validated?: boolean; gates?: GateInfo;
};

export type ShadowTB = { model: string; name: string; score: number; threshold: number; flag: boolean; status: string; gates: GateInfo };

export type SecondOpinion = {
  is_chest_xray: boolean; projection: string; image_quality: string; quality_notes: string;
  tb_likelihood: number; abnormal: boolean; observed_findings: string[]; model: string;
};

export type Measured = { auc?: number; auc_ci?: [number, number]; n?: number; sensitivity?: number; specificity?: number; threshold?: number; coverage?: string } | null;
export type PanelRead = { status: string; name: string; tb_likelihood?: number; abnormal?: boolean; key_finding?: string; seconds?: number; detail?: string; measured?: Measured };

export type Result = {
  mode: string; engine_version: string; validated_for_clinical_use: boolean;
  quality: { status: string; reason: string; projection?: string; image_quality?: string };
  second_opinion: SecondOpinion | null;
  tb: TB | null;
  tb_shadow: ShadowTB[];
  disagreements: { source: string; escalates: boolean; detail: string }[];
  triage: { priority: string; reasons: string[] };
  regions: Region[];
  heatmap_source?: string;
  observations: Score[];
  verified: Json;
  report_parts: { findings: string; impression: string; patient_summary: string; model: string } | null;
  unsupported: { sentence: string; concept: string }[];
  report: string;
  engines: Record<string, EngineState>;
  audit: Json;
  panel?: Record<string, PanelRead>;
  pacs_writeback?: boolean | string;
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
  created_at: string;
  study_instance_uid: string;
  ohif_url: string;
  status: string;
  triage: { priority: string; reasons: string[] } | null;
  tb: TB | null;
  report_status: string | null;
  analysis?: Analysis | null;
  report?: { text: string; status: string; reviewer: string; updated_at: string } | null;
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

export const api = {
  studies: () => fetch("/api/studies", { cache: "no-store" }).then(j<Study[]>),
  study: (id: string) => fetch(`/api/studies/${id}`, { cache: "no-store" }).then(j<Study>),
  status: () => fetch("/api/status", { cache: "no-store" }).then(j<Json>),
  registry: () => fetch("/api/registry", { cache: "no-store" }).then(j<Json>),
  audit: (id: string) => fetch(`/api/studies/${id}/audit`, { cache: "no-store" }).then(j<Json[]>),
  panel: () => fetch("/api/panel", { cache: "no-store" }).then(j<{ readers: { id: string; name: string; measured: Measured }[]; measured: Record<string, Measured> }>),
  runPanel: (id: string, reader: string) => fetch(`/api/studies/${id}/panel/${reader}`, { method: "POST" }).then(j<Json>),
  accuracy: () => fetch("/api/accuracy", { cache: "no-store" }).then(j<Json>),
  upload: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return fetch("/api/studies", { method: "POST", body: fd }).then(j<Study>);
  },
  reanalyze: (id: string) => fetch(`/api/studies/${id}/analyze`, { method: "POST" }).then(j<Analysis>),
  saveReport: (id: string, body: { text: string; status: string; reviewer: string }) =>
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
