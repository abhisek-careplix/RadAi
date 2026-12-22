"""How a stored result reads to the person looking at it: the one place that turns engine output into display text.

Two audiences (Settings.audience, per deployment; `set_audience` lets a request carry its own later, for example
from an IAP group):
- internal (the CarePlix team): clinical wording on every screen, with all model information kept in the result
  for the AI details tab and the AI models pages (models, versions, gates, operating points, research outputs).
- customer: clinical wording only, from models that passed the performance gate. Research outputs are left out:
  they never set the priority, never show, and no model, dataset, vendor, gate or operating point is named.

Applied when a study is served, so earlier analyses read the same way without being re-run. It never changes a
score or a flag. For a customer it re-derives the priority from cleared outputs only.
"""
from __future__ import annotations

import contextvars
import copy
import re

from ..config import get_settings

AUDIENCES = ("internal", "customer")
_audience: contextvars.ContextVar[str | None] = contextvars.ContextVar("radai_audience", default=None)


def audience() -> str:
    a = _audience.get() or get_settings().audience
    return a if a in AUDIENCES else "customer"  # an unknown setting never exposes model information


def set_audience(value: str | None):
    return _audience.set(value)


def is_internal() -> bool:
    return audience() == "internal"


def may_be_internal(email: str) -> bool:
    """A CarePlix account (Settings.internal_domains) may read the internal view."""
    domain = email.rsplit("@", 1)[-1].strip().lower() if "@" in (email or "") else ""
    allowed = {d.strip().lower() for d in get_settings().internal_domains.split(",") if d.strip()}
    return bool(domain) and domain in allowed


def chosen_audience(asked: str, email: str) -> str | None:
    """The audience for one request: the reader's choice when they may make it, else None (the deployment's
    setting). Anyone may ask for the customer view; only a CarePlix account for the internal one; any other
    signed-in account is always a customer."""
    if asked == "customer" or (asked == "internal" and may_be_internal(email)):
        return asked
    if email and not may_be_internal(email):
        return "customer"
    return None


# A governance line: about a model's gates or licence, not about the patient (internal notes only).
GOVERNANCE = re.compile(r"licen[cs]e|gate|research only|research mode|non-commercial|awaiting", re.IGNORECASE)
RESEARCH_NOTE = "Some findings come from a research-only model that has not passed every CarePlix gate."
# Time-critical when a cleared model flags it: the findings a radiologist phones about.
CRITICAL = re.compile(r"intracranial haemorrhage|subdural|epidural|pneumothorax|pneumomediastinum", re.IGNORECASE)
BLEED_TYPE = {"Intraparenchymal haemorrhage": "intraparenchymal", "Intraventricular haemorrhage": "intraventricular",
              "Subdural haemorrhage": "subdural", "Epidural haemorrhage": "epidural",
              "Subarachnoid haemorrhage": "subarachnoid"}
PLAIN_NAME = {"Object": "Foreign object or device"}
SLICES = re.compile(r"axial slices (\d+)-(\d+) of (\d+)(?: \(feet to head\))?")
NOTE_TEXT = {  # engine notes said plainly
    "No fracture model result: read manually": "No AI result for this study: read it manually",
    "CT service not connected on this server: study stored for manual reading": "The AI could not read this study: read it manually",
    "CT models did not return a result: read manually": "The AI could not read this study: read it manually",
}
TB_PRODUCT = "CarePlix TB screening"
# Chest CT measurements and the task whose gate clears each model
MEASURE_TASK = {"sybil": "lung_cancer_risk", "ai-cac": "cac_score", "emphysema-laa950": "emphysema"}


def finding_name(name: str) -> str:
    return PLAIN_NAME.get(name, name)


def location(text: str | None) -> str | None:
    """"axial slices 12-30 of 36 (feet to head)" -> "slices 12–30 of 36"."""
    if not text:
        return text
    return SLICES.sub(lambda m: f"slice {m[1]} of {m[3]}" if m[1] == m[2] else f"slices {m[1]}–{m[2]} of {m[3]}", text)


def tb_cleared(tb: dict | None) -> bool:
    """The TB model passed its performance gate (licence sign-off is a separate commercial question)."""
    if not tb:
        return False
    pg = (tb.get("gates") or {}).get("performance_gate")
    return bool(pg.get("passed")) if isinstance(pg, dict) else bool(tb.get("validated"))


def measurement_cleared(m: dict) -> bool:
    from .multi import gate_status

    task = MEASURE_TASK.get(str(m.get("model", "")))
    return bool(task and gate_status(m["model"], task).get("performance_gate"))


def is_critical(result: dict) -> bool:
    return any(f.get("flag") and f.get("validated") and (f.get("urgency") == "critical" or CRITICAL.search(f["name"]))
               for f in result.get("findings") or [] if f.get("name"))


# ---------------------------------------------------------------- priority and its reasons

def view(result: dict | None) -> dict | None:
    """The triage of a stored result as served: {priority, reasons, notes, critical}. Reasons are clinical
    statements (scores live in the findings list); notes are governance lines, for the CarePlix team only."""
    tri = (result or {}).get("triage")
    if not tri:
        return tri
    internal = is_internal()
    if (result.get("module") or "chest_xray") == "chest_xray":
        priority, reasons = _cxr(result, tri, internal)
    else:
        priority, reasons = _module(result, tri, internal)
    notes = _notes(result, tri) if internal else []
    return {"priority": priority, "reasons": list(dict.fromkeys(reasons)), "notes": notes,
            "critical": is_critical(result)}


def _quality_reason(q: dict) -> str:
    r = q.get("reason") or ""
    if r.startswith("Not a chest radiograph"):
        return "Not a chest radiograph: check the image"
    if r.startswith("Lateral view"):
        return "Lateral view: the AI reads frontal chest X-rays only"
    return f"Image not suitable for AI reading{': ' + r if r and r != 'Non-diagnostic image' else ''}"


def _cxr(result: dict, tri: dict, internal: bool) -> tuple[str, list[str]]:
    q, tb = result.get("quality") or {}, result.get("tb") or {}
    if q.get("status") == "reject" or tri.get("priority") == "check image":
        return "check image", [_quality_reason(q)]
    call = tb.get("call") or "unavailable"
    if call == "unavailable" or (not internal and not tb_cleared(tb)):
        return "manual read", ["No TB result from the AI: read this study manually"]
    reasons = []
    if call == "positive":
        reasons.append("TB screening positive")
    elif call == "indeterminate":
        reasons.append("TB screening indeterminate: the score is close to the alert level")
    if internal:
        for d in result.get("disagreements") or []:
            if d.get("escalates"):
                n = re.search(r"(\d+)/100", d.get("detail", ""))
                reasons.append(f"Second AI read: TB likely{f' ({n[1]}/100)' if n else ''}")
    if q.get("status") == "limited":
        from .decide import technique_notes

        notes = technique_notes(q.get("reason"))
        reasons.append(f"Image quality limited{': ' + notes if notes else ''}")
    hot = [f for f in result.get("findings") or []
           if f.get("flag") and f.get("urgency") in ("urgent", "critical") and (internal or f.get("validated"))]
    reasons += [f"{finding_name(f['name'])} ({f['urgency']})" for f in hot]
    if internal:
        return tri["priority"], reasons
    return ("review first" if call in ("positive", "indeterminate") or hot else "routine"), reasons


def _module(result: dict, tri: dict, internal: bool) -> tuple[str, list[str]]:
    module = result.get("module")
    allf = result.get("findings") or []
    shown = [f for f in allf if internal or f.get("validated")]
    flagged = [f for f in shown if f.get("flag")]
    notes = [NOTE_TEXT.get(n, n) for n in result.get("notes") or []]
    reasons: list[str] = []
    if module == "head_ct":
        types = [BLEED_TYPE[f["name"]] for f in flagged if f["name"] in BLEED_TYPE]
        if types or any(f["name"].startswith("Any intracranial") for f in flagged):
            reasons.append("Intracranial haemorrhage flagged" + (f": {', '.join(types)}" if types else ""))
    elif module == "chest_ct":
        nodules = [f for f in flagged if re.match(r"Lung nodule \d", f["name"])]
        if nodules:
            big = max(nodules, key=lambda f: f.get("diameter_mm") or 0)
            reasons.append(f"{len(nodules)} lung nodule{'s' if len(nodules) > 1 else ''} flagged; largest "
                           f"{(big.get('diameter_mm') or 0):.0f} mm" + (f", {big['location']}" if big.get("location") else ""))
        elif any(f["name"] == "Lung nodule present" for f in flagged):
            reasons.append("Lung nodule flagged")
        reasons += [f"{f['name']} flagged" for f in flagged if "nodule" not in f["name"].lower()]
    else:
        reasons += [f"{finding_name(f['name'])} flagged" for f in flagged]
    reasons += notes
    if internal:
        return tri["priority"], reasons
    if allf and not any(f.get("validated") for f in allf):  # only research models read this exam
        return "manual read", ["The AI does not yet read this exam for clinical use: read it manually", *notes]
    urgent = bool(flagged)
    if module == "chest_ct":  # nodules under 8 mm are a follow-up, not a reason to read first
        biggest = max((f.get("diameter_mm") or 0 for f in flagged), default=0)
        urgent = biggest >= 8 or any("nodule" not in f["name"].lower() for f in flagged)
    if not allf and tri.get("priority") in ("manual read", "check image"):
        return tri["priority"], reasons
    return ("review first" if urgent else "routine"), reasons


RESEARCH_FLAG = re.compile(r"\(research only[^)]*\)\s*$", re.IGNORECASE)  # a finding line, said once as RESEARCH_NOTE


def _notes(result: dict, tri: dict) -> list[str]:
    notes = [r for r in tri.get("reasons") or []
             if GOVERNANCE.search(r) and "≥" not in r and not RESEARCH_FLAG.search(r)]
    if any(f.get("flag") and not f.get("validated") for f in result.get("findings") or []):
        notes.append(RESEARCH_NOTE)
    return list(dict.fromkeys(notes + list(tri.get("notes") or [])))


# ---------------------------------------------------------------- the result as the audience may see it

def _evidence_label(e: dict) -> str:
    label = e.get("label", "")
    m = re.match(r"Haemorrhage p=([\d.]+) \(most likely (\w+) [\d.]+\)", label)
    if m:
        return f"Bleed signal {m[1]} · most likely {m[2]}"
    return re.sub(r", score [\d.]+", "", label)  # "Nodule 1: 5 mm, score 0.95, left upper lobe"


def _finding(f: dict, internal: bool) -> dict:
    out = dict(f) if internal else {k: f[k] for k in (
        "name", "score", "threshold", "flag", "urgency", "location", "diameter_mm", "volume_ml", "size_category",
        "slice", "box_zyx_mm") if k in f}
    out["name"] = finding_name(f.get("name", ""))
    if out.get("location"):
        out["location"] = location(out["location"])
    return out


def public(result: dict | None) -> dict | None:
    """The stored result as the current audience may see it. Internal: everything, with clinical labels.
    Customer: clinical content from cleared models only; every model, version, gate and research output removed."""
    if not result:
        return result
    internal = is_internal()
    module = result.get("module") or "chest_xray"
    if internal:
        out = copy.copy(result)
        out["findings"] = [_finding(f, True) for f in result.get("findings") or []]
        if result.get("evidence"):
            out["evidence"] = [{**e, "label": _evidence_label(e)} for e in result["evidence"]]
        out["notes"] = [NOTE_TEXT.get(n, n) for n in result.get("notes") or []]
        return out
    out: dict = {k: result[k] for k in ("image", "series", "report", "unsupported", "decision_support_only",
                                        "clinician_review_required") if k in result}
    if out.get("report"):
        out["report"] = clean_draft(out["report"])
    out["module"] = module
    if module == "chest_xray":
        tb = result.get("tb") or {}
        cleared = tb_cleared(tb)
        q = result.get("quality") or {}
        out["quality"] = {k: q[k] for k in ("status", "reason", "projection", "image_quality") if k in q}
        if out["quality"].get("status") in ("ok", "limited") and out["quality"].get("reason"):
            from .decide import technique_notes  # the quality check's notes, without any clinical clause

            out["quality"]["reason"] = technique_notes(out["quality"]["reason"])
        out["tb"] = ({k: tb[k] for k in ("call", "score", "threshold", "band", "flag") if k in tb}
                     | {"product": TB_PRODUCT}) if cleared else None
        from_tb = bool(cleared and str(result.get("heatmap_source") or "").startswith(str(tb.get("name") or "~")))
        out["heatmap_source"] = TB_PRODUCT if from_tb else None
        out["regions"] = [{**r, "label": "AI evidence"} for r in result.get("regions") or []
                          if from_tb and r.get("label") == "TB model evidence"]
        out["findings"] = [_finding(f, False) for f in result.get("findings") or [] if f.get("validated")]
        v = result.get("verified") or {}
        out["verified"] = {
            "tb_screening": {k: (v.get("tb_screening") or {}).get(k) for k in ("result", "evidence_location")}
            if cleared else {"result": "unavailable"},
            "other_findings": [{"name": f["name"]} for f in out["findings"] if f.get("flag")] or "none flagged"}
        summary = (result.get("report_parts") or {}).get("patient_summary")
        out["report_parts"] = {"patient_summary": summary} if summary else None
    else:
        out["findings"] = [_finding(f, False) for f in result.get("findings") or [] if f.get("validated")]
        out["measurements"] = {k: {kk: v[kk] for kk in ("value", "unit", "category") if kk in v}
                               for k, v in (result.get("measurements") or {}).items() if measurement_cleared(v)}
        cleared_module = bool(out["findings"])
        out["evidence"] = [{**e, "label": _evidence_label(e)} for e in result.get("evidence") or []
                           if cleared_module and e.get("kind") in ("ich_probability", "nodule")]
        out["notes"] = [NOTE_TEXT.get(n, n) for n in result.get("notes") or []]
    return out


# Lines earlier engine versions wrote into the AI draft: model, gate and engine provenance, not clinical text.
_DRAFT_INTERNAL = re.compile(r"^(CAREPLIX RADAI · AI-ASSISTED DRAFT.*|TB model: .*|Engine \d[\d.]* · mode .*|AI draft by .*|"
                             r"Engine flagged \d+ statement.*|ENGINE CHECK: .*|  - \[.*)$")
_DRAFT_REWORD = [("[Report model unavailable; radiologist to dictate.]", "[No AI draft for this study: dictate the findings.]"),
                 ("IMAGE NOT SUITABLE FOR AI TRIAGE:", "Image not suitable for AI reading:"),
                 ("EXAM: Non-contrast head ct", "EXAM: Non-contrast head CT"), ("EXAM: Chest ct", "EXAM: Chest CT")]


def clean_draft(text: str) -> str:
    """An unsigned AI draft as a customer reads it: clinical lines only. Signed reports are never passed here."""
    lines = [ln for ln in (text or "").splitlines() if not _DRAFT_INTERNAL.match(ln)]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    for a, b in _DRAFT_REWORD:
        out = out.replace(a, b)
    return out


def flagged_names(result: dict | None) -> list[str]:
    return [finding_name(f["name"]) for f in (result or {}).get("findings") or []
            if f.get("flag") and (is_internal() or f.get("validated"))][:4]


def public_tb(result: dict | None) -> dict | None:
    tb = (result or {}).get("tb")
    if not tb or is_internal():
        return tb
    return ({k: tb[k] for k in ("call", "score", "threshold", "band", "flag") if k in tb}
            | {"product": TB_PRODUCT}) if tb_cleared(tb) else None
