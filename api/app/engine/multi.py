"""CarePlix Engine for the modules beyond chest X-ray TB: bone X-ray (fractures), head CT, chest CT.

Same rules as the TB pipeline:
- every finding comes from a model the registry routes, and is "validated" only if that model passed the
  task's performance gate (research mode shows everything else, labelled);
- flagged findings can only raise priority; the reading clinician decides;
- MedGemma drafts the report from the verified list only, and a post-check flags unsupported sentences;
- every step is traced (model, version, seconds, input hash).
"""
from __future__ import annotations

import hashlib
import re
import time
import traceback
from datetime import UTC, datetime
from collections.abc import Callable
from typing import Any

from ..config import get_settings
from . import registry
from .decide import NEGATION

MODULE_LABEL = {"chest_xray": "chest radiograph", "msk_xray": "musculoskeletal radiograph",
                "head_ct": "non-contrast head CT", "chest_ct": "chest CT"}
PRIMARY_TASK = {"msk_xray": "fracture_detect", "head_ct": "ich_detect", "chest_ct": "nodule_detect"}
TASK_OF_MODEL_PREFIX = {"fracture": "fracture_detect", "ich": "ich_detect", "monai": "nodule_detect",
                        "nodule": "nodule_detect", "sybil": "lung_cancer_risk", "ai-cac": "cac_score"}
CONCEPTS = {
    "msk_xray": {"fracture": r"fractur|broken|\bbreak\b", "dislocation": r"dislocat|subluxat",
                 "lesion": r"lesion|lytic|sclerotic|tumou?r|\bmass\b", "effusion": r"effusion"},
    "head_ct": {"haemorrhage": r"ha?emorrhag|bleed|ha?ematoma", "infarct": r"infarct|ischa?emi|stroke",
                "fracture": r"fractur", "midline_shift": r"midline shift|mass effect|herniat|effacement",
                "mass": r"\bmass\b|tumou?r|neoplas", "hydrocephalus": r"hydroceph|ventriculomegal"},
    "chest_ct": {"nodule": r"nodul|\bmass\b|neoplas|malignan|cancer|tumou?r", "emphysema": r"emphysem",
                 "calcium": r"calcif|calcium|agatston", "consolidation": r"consolidat|pneumonia|ground[- ]glass",
                 "effusion": r"effusion", "pneumothorax": r"pneumothora"},
}
# Anatomy outside the exam: a draft that describes it is inventing findings no model produced.
OUT_OF_SCOPE = {
    "msk_xray": r"\blungs?\b|heart|cardi|mediastin|pleura|pneumothora|consolidat|hil(um|ar)",
    "head_ct": r"\blungs?\b|heart|cardi|mediastin|pleura|abdom|liver",
    "chest_ct": r"\bbrain\b|intracranial|cerebr|ventricles of the brain",
}
MEASURED = {"calcium", "emphysema"}  # concepts that come as measurements: a sentence may report their value
MIN_CT_SLICES = 10  # a lone slice or a few key images cannot be read by the 3D CT models
EMPHYSEMA_LAA = 6.0  # % lung volume below -950 HU commonly reported as visual-emphysema range


def _err(e: Exception) -> str:
    msg = str(e).splitlines()[0][:240] if str(e) else ""
    return f"{type(e).__name__}: {msg}" if msg else type(e).__name__


def task_for(model: str, module: str) -> str:
    m = (model or "").lower()
    for k, t in TASK_OF_MODEL_PREFIX.items():
        if k in m:
            return t
    return PRIMARY_TASK.get(module, "findings")


def gate_status(model: str, task: str) -> dict:
    """Licence + performance gate for a model on a task (unknown models are simply not validated)."""
    reg = registry.registry()
    mid = next((k for k, v in reg["models"].items() if model and (k == model or v.get("checkpoint") == model)), None)
    if mid is None or task not in reg["tasks"]:
        return {"model_id": model, "validated": False, "performance_gate": False, "licence_gate": False,
                "reasons": ["not yet registered in the CarePlix model registry"]}
    perf, lic = registry.performance_gate(mid, task), registry.licence_gate(mid)
    validated = (perf.passed and lic.passed) if get_settings().engine_mode == "clinical" else perf.passed
    return {"model_id": mid, "name": reg["models"][mid].get("name", mid), "validated": validated,
            "performance_gate": perf.passed, "licence_gate": lic.passed, "reasons": perf.reasons + lic.reasons}


def verified_concepts(module: str, findings: list[dict], measurements: dict) -> set[str]:
    out = set()
    for f in findings:
        if f.get("flag"):
            for c, pat in CONCEPTS.get(module, {}).items():
                if re.search(pat, f["name"], re.I):
                    out.add(c)
    for name, m in measurements.items():
        n = name.lower()
        if "agatston" in n or "calcium" in n or "cac" in n:
            if (m.get("value") or 0) > 0:
                out.add("calcium")
        if "emphysema" in n or "laa" in n:
            if (m.get("value") or 0) >= EMPHYSEMA_LAA:
                out.add("emphysema")
    return out


def assessed_concepts(module: str, findings: list[dict], measurements: dict) -> set[str]:
    """Concepts some model actually scored on this study, flagged or not: only these may be reported as absent."""
    out = set()
    for f in findings:
        for c, pat in CONCEPTS.get(module, {}).items():
            if re.search(pat, f["name"], re.I):
                out.add(c)
    for name in measurements:
        n = name.lower()
        if "agatston" in n or "calcium" in n or "cac" in n:
            out.add("calcium")
        if "emphysema" in n or "laa" in n:
            out.add("emphysema")
    return out


# "Normal"-type wording: reassurance a draft may only give about something a model assessed
REASSURANCE = re.compile(r"unremarkable|\bintact\b|\bnormal\b|within normal limits|no (other |further )?(acute |"
                         r"significant )?abnormalit", re.I)


def unsupported(module: str, text: str, concepts: set[str], assessed: set[str] | None = None) -> list[dict]:
    """Sentences not backed by the verified list:
    - ANY statement (even a negative one) about anatomy outside the exam - "the lungs are clear" in a wrist X-ray;
    - a finding asserted that no model flagged;
    - an absence or "normal" claim about something no model assessed - "no dislocation", "soft tissues are
      unremarkable" when only a fracture model ran. Absence of an assessed finding ("no fracture") is allowed."""
    assessed = assessed if assessed is not None else set(concepts)
    flags = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        s = sent.strip()
        if not s:
            continue
        oos = OUT_OF_SCOPE.get(module)
        if oos and re.search(oos, s, re.IGNORECASE):
            flags.append({"sentence": s[:240], "concept": "outside this exam (not assessed by any model)"})
            continue
        mentioned = [c for c, pat in CONCEPTS.get(module, {}).items() if re.search(pat, s, re.I)]
        reassures = bool(REASSURANCE.search(s))
        if NEGATION.search(s) or reassures:
            missing = [c for c in mentioned if c not in assessed]
            if missing:
                flags.append({"sentence": s[:240], "concept": f"{missing[0]}: not assessed by any model"})
            elif reassures and not mentioned:
                flags.append({"sentence": s[:240], "concept": "reassurance about anatomy no model assessed"})
            continue
        for c in mentioned:
            if c in MEASURED and c in assessed and re.search(r"\d", s):
                continue  # reports a measured value ("calcium score is 0"), which a model produced
            if c not in concepts:
                flags.append({"sentence": s[:240], "concept": c})
                break
    return flags


def triage(module: str, findings: list[dict], measurements: dict, notes: list[str]) -> dict:
    flagged = [f for f in findings if f.get("flag")]
    reasons = []
    details = {f.get("detail") for f in flagged}
    common = next(iter(details)) if len(flagged) > 1 and len(details) == 1 else None  # e.g. one operating point
    for f in flagged:
        extra = f" ({f['detail']})" if f.get("detail") and f.get("detail") != common else ""
        reasons.append(f"{f['name']} flagged ({f['score']:.2f} ≥ {f['threshold']:.2f}){extra}")
        if not f.get("validated"):
            reasons.append(f"{f['name']}: research only, model not yet gate-cleared")
    if common:
        reasons.append(common)
    urgent = bool(flagged)
    if module == "chest_ct":  # nodules under 8 mm are a follow-up, not a reason to read first
        biggest = max((f.get("diameter_mm") or 0 for f in flagged), default=0)
        urgent = biggest >= 8 or any("nodule" not in f["name"].lower() for f in flagged)
    reasons += notes
    return {"priority": "review first" if urgent else "routine", "reasons": reasons}


def draft(module: str, verified: dict, image=None) -> dict:
    """Text-only on purpose: given the image, MedGemma describes anatomy no CarePlix model assessed."""
    from ..models import medgemma

    return medgemma.draft_module(MODULE_LABEL[module], verified, None)


def exam_title(module: str) -> str:
    label = MODULE_LABEL[module]
    return label[:1].upper() + label[1:]  # "Non-contrast head CT" (str.capitalize would lower-case "CT")


def compose(module: str, parts: dict | None, flags: list[dict], validated_any: bool) -> str:
    """Clinical text only: this becomes the signed report. The editor shows it is an AI draft and highlights
    unsupported sentences (`flags`); which model drafted it, and its gates, are in the analysis (AI details)."""
    if not parts:
        return ""
    return "\n".join([f"EXAM: {exam_title(module)}", "", "FINDINGS:", parts["findings"], "",
                      "IMPRESSION:", parts["impression"]])


def _finish(module: str, findings: list[dict], measurements: dict, notes: list[str], engines: dict, trace: dict,
            image=None, extra: dict | None = None) -> dict:
    s = get_settings()
    out: dict[str, Any] = {"module": module, "findings": findings, "measurements": measurements, "notes": notes,
                           **(extra or {})}
    out["triage"] = triage(module, findings, measurements, notes)
    concepts = verified_concepts(module, findings, measurements)
    assessed = assessed_concepts(module, findings, measurements)
    # What the draft may say: clinical facts only (no model, dataset or operating-point text, which would end up
    # in the signed report). A customer deployment drafts from cleared findings only.
    from .present import location as plain_location

    drafted = [f for f in findings if s.audience == "internal" or f.get("validated")]
    verified = {"exam": MODULE_LABEL[module],
                "flagged_findings": [{k: (plain_location(f.get(k)) if k == "location" else f.get(k))
                                      for k in ("name", "location", "diameter_mm", "volume_ml")
                                      if f.get(k) is not None} for f in drafted if f.get("flag")],
                "not_flagged": [f["name"] for f in drafted if not f.get("flag")],
                "measurements": {k: f"{v.get('value')} {v.get('unit', '')}".strip() for k, v in measurements.items()},
                "notes": notes}
    out["verified"] = verified
    parts, t = None, time.monotonic()
    if not findings and not measurements:  # nothing verified: a draft could only invent or falsely reassure
        engines["medgemma"] = {"state": "skipped", "detail": "no model findings to report", "role": "report"}
    elif "medgemma" in s.enabled:
        try:
            parts = draft(module, verified, image)
            engines["medgemma"] = {"state": "completed", "seconds": round(time.monotonic() - t, 2), "role": "report"}
        except Exception as e:  # noqa: BLE001
            engines["medgemma"] = {"state": "failed", "detail": _err(e), "role": "report"}
    out["report_parts"] = parts
    out["unsupported"] = unsupported(module, (parts or {}).get("findings", "") + " " + (parts or {}).get("impression", ""),
                                     concepts, assessed) if parts else []
    out["report"] = compose(module, parts, out["unsupported"], any(f.get("validated") for f in findings)) or (
        f"EXAM: {exam_title(module)}\n\nFINDINGS:\n[No AI draft for this study: dictate the findings.]")
    out["engines"] = engines
    out["decision_support_only"] = True
    out["clinician_review_required"] = True
    out["mode"] = s.engine_mode
    out["engine_version"] = registry.registry()["engine"]["version"]
    trace["seconds"] = round(time.monotonic() - trace.pop("_t0"), 2)
    out["audit"] = trace
    return out


def _trace(data: bytes) -> dict:
    return {"engine_version": registry.registry()["engine"]["version"], "mode": get_settings().engine_mode,
            "registry_digest": registry.registry_digest(), "input_sha256": hashlib.sha256(data).hexdigest(),
            "started_at": datetime.now(UTC).isoformat(timespec="seconds"), "_t0": time.monotonic(), "steps": []}


def _step(engines: dict, trace: dict, name: str, role: str, fn: Callable[[], Any]) -> Any:
    t = time.monotonic()
    try:
        val = fn()
        st = {"state": "completed", "seconds": round(time.monotonic() - t, 2)}
    except Exception as e:  # noqa: BLE001 - recorded, never replaced by a fake result
        traceback.print_exc()
        val, st = None, {"state": "failed", "detail": _err(e), "seconds": round(time.monotonic() - t, 2)}
    engines[name] = {**st, "role": role}
    trace["steps"].append({"model": name, "role": role, **st})
    return val


# ---------- bone X-ray ----------

def analyze_msk(im, raw: bytes) -> dict:
    from ..models import GPU_LOCK

    engines, trace, notes = {}, _trace(raw), []

    op = registry.registry()["tasks"]["fracture_detect"].get("operating_point", "standard")

    def run():
        from ..models import fracture

        with GPU_LOCK:
            return fracture.run(im, operating_point=op)
    r = _step(engines, trace, "fracture", "fracture detection", run) or {}
    findings, regions = [], []
    fx = r.get("fracture")
    if fx and fx.get("score") is not None:
        g = gate_status(fx.get("model", ""), "fracture_detect")
        findings.append({"name": "Fracture", "score": fx["score"], "threshold": fx["threshold"], "flag": fx["flag"],
                         "model": fx.get("model"), "version": fx.get("version"), "validated": g["validated"],
                         "gates": g})
    W, H = im.size
    for b in r.get("boxes", []):
        x0, y0, x1, y1 = b["box"]
        regions.append({"box": [round(x0 / W, 4), round(y0 / H, 4), round((x1 - x0) / W, 4), round((y1 - y0) / H, 4)],
                        "label": f"{b.get('label', 'fracture')} {b['score']:.2f}", "kind": "detector"})
    for k, v in (r.get("models") or {}).items():  # fracture.run reports {ok, error, ms}; the UI reads state/seconds
        engines[k] = {"state": "completed" if v.get("ok") else "failed", "seconds": round(v.get("ms", 0) / 1000, 2),
                      "detail": v.get("error") or v.get("note") or v.get("version") or "",
                      "role": "fracture localisation (boxes only)" if k == "fracture_yolo" else "fracture detection"}
    if not findings:
        notes.append("No fracture model result: read manually")
    return _finish("msk_xray", findings, {}, notes, engines, trace, im,
                   {"regions": regions, "image": {"width": W, "height": H}})


# ---------- CT (head, chest) via the radai-ct service ----------

def _ct_headers() -> dict:
    s = get_settings()
    if s.ct_auth == "google":
        from ..gcp import audience, id_token

        return {"Authorization": f"Bearer {id_token(audience(s.ct_url))}"}
    return {}


SLICE_RANGE = re.compile(r"axial slices (\d+)-(\d+) of (\d+)")
ANY_BLEED = "Any intracranial haemorrhage"
TYPE_NAMED_AT = 0.5


def name_bleed_types(findings: list[dict]) -> list[dict]:
    """Triage keeps the any-haemorrhage high-sensitivity threshold (a missed bleed costs more than an extra read),
    but a bleed type is only named when the model gives it at least even odds and a bleed is flagged at all.
    At the per-type high-sensitivity thresholds (as low as 0.03) one scan was called subdural, intraparenchymal,
    subarachnoid and epidural at once, which no reader would accept. Scores are unchanged."""
    bleed = any(f["name"] == ANY_BLEED and f.get("flag") for f in findings)
    out = []
    for f in findings:
        if f["name"] == ANY_BLEED or "haemorrhage" not in f["name"].lower():
            out.append(f)
            continue
        thr = max(float(f["threshold"]), TYPE_NAMED_AT)
        g = {**f, "threshold": thr, "flag": bool(bleed and f["score"] >= thr),
             "detail": f"Bleed type named at a model probability of {thr:.2f} or more, when a haemorrhage is "
                       f"flagged; screening threshold {float(f['threshold']):.2f}"}
        if not g["flag"]:
            g.pop("location", None)
        out.append(g)
    return out


def analyze_ct(module: str, series_id: str, series_meta: dict, archive: Callable[[], bytes] | None = None) -> dict:
    """CT studies go to the radai-ct service. With CT_SOURCE=pacs (Cloud Run) it pulls the series from Orthanc by
    id, because Cloud Run caps a request at 32 MB; otherwise the API posts the series archive itself."""
    import httpx

    s = get_settings()
    pacs = s.ct_source == "pacs" or archive is None
    data = b"" if pacs else archive()
    engines, trace, notes = {}, _trace(data or series_id.encode()), []
    if not s.ct_url:
        notes.append("CT service not connected on this server: study stored for manual reading")
        return _finish(module, [], {}, notes, engines, trace)
    n = int(series_meta.get("instances") or 0)
    if 0 < n < MIN_CT_SLICES:
        notes.append(f"Only {n} CT image{'s' if n != 1 else ''} in this series: upload the whole series "
                     "(a zip or all of its DICOM files) for AI analysis")
        return _finish(module, [], {}, notes, engines, trace)

    def call():
        base = s.ct_url.rstrip("/")
        if pacs:
            r = httpx.post(f"{base}/analyze/{module}/series/{series_id}", headers=_ct_headers(), timeout=s.ct_timeout_s)
        else:
            r = httpx.post(f"{base}/analyze/{module}", headers=_ct_headers(),
                           files={"file": ("series.zip", data, "application/zip")}, timeout=s.ct_timeout_s)
        r.raise_for_status()
        body = r.json()  # the service streams heartbeat spaces before the JSON (valid leading whitespace)
        if isinstance(body, dict) and body.get("error"):
            raise RuntimeError(f"CT service ({body.get('status', 500)}): {body['error']}")
        return body
    out = _step(engines, trace, "radai-ct", f"{module} models", call) or {}
    if out.get("input_sha256"):
        trace["input_sha256"] = out["input_sha256"]
    findings = []
    for f in out.get("findings", []):
        if "score" not in f:
            continue
        task = task_for(f.get("model", ""), module)
        g = gate_status(f.get("model", ""), task)
        findings.append({**f, "task": task, "validated": g["validated"], "gates": g})
    for f in findings:  # the CT service counts slices from 0; readers (and the viewer) count from 1
        if f.get("location"):
            f["location"] = SLICE_RANGE.sub(lambda m: f"axial slices {int(m[1]) + 1}-{int(m[2]) + 1} of {m[3]}", f["location"])
    if module == "head_ct":
        findings = name_bleed_types(findings)
    findings.sort(key=lambda f: (not f.get("flag"), -f["score"]))
    for k, v in (out.get("models") or {}).items():
        engines[k] = {**v, "role": task_for(k, module)}
    ser = out.get("series") or {}
    spacing = ser.get("spacing_mm") or [0, 0, 0]
    if module == "chest_ct" and spacing and spacing[0] > 3:
        notes.append(f"Slices are {spacing[0]:.1f} mm thick: small nodules can be missed")
    if not out:
        notes.append("CT models did not return a result: read manually")
    return _finish(module, findings, out.get("measurements") or {}, notes, engines, trace, None,
                   {"evidence": out.get("evidence") or [], "series": {**series_meta, **ser}})
