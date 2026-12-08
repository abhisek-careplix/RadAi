"""CarePlix Engine, Track step: the next action each result calls for, from published rules.

The engine only SUGGESTS follow-ups; a named person accepts, completes or dismisses each one. Rules:
- TB: WHO consolidated guidelines (2021/2024): abnormal screening X-ray -> confirm with a WHO-recommended
  rapid molecular test (Xpert MTB/RIF Ultra, Truenat).
- Pulmonary nodules: Fleischner Society 2017 (incidental solid nodules, adults >= 35, no cancer history) for
  size-based intervals; screening programmes should use Lung-RADS instead (shown as a note).
- Intracranial haemorrhage: emergency neurosurgical review (time-critical).
- Coronary calcium: CAC >= 100 supports a cardiovascular risk and statin discussion (ACC/AHA 2018/2019).
- Fracture: orthopaedic review.
"""
from __future__ import annotations

FLEISCHNER = "Fleischner Society 2017 guideline for incidental solid pulmonary nodules"


def _f(kind, title, reason, urgency, due_days, rule, model=None):
    return {"kind": kind, "title": title, "reason": reason, "urgency": urgency, "due_days": due_days,
            "source": {"rule": rule, "model": model}}


def suggest(module: str, result: dict) -> list[dict]:
    out: list[dict] = []
    if module == "chest_xray":
        tb = result.get("tb") or {}
        if tb.get("call") in ("positive", "indeterminate"):
            out.append(_f("sputum_test", "Sputum rapid molecular TB test (Xpert Ultra or Truenat)",
                          f"TB screening {tb['call']} on chest X-ray (score {tb.get('score', 0):.2f})", "urgent", 1,
                          "WHO TB guidelines: confirm abnormal screening X-ray with a rapid molecular test",
                          tb.get("model")))
        return out
    findings = result.get("findings") or []
    meas = result.get("measurements") or {}
    flagged = [f for f in findings if f.get("flag")]
    if module == "head_ct" and flagged:
        names = ", ".join(f["name"] for f in flagged)
        out.append(_f("neuro_urgent", "Emergency review of possible intracranial haemorrhage",
                      f"Flagged on head CT: {names}", "urgent", 0, "Time-critical finding: notify the treating team",
                      flagged[0].get("model")))
    if module == "msk_xray" and flagged:
        out.append(_f("ortho", "Orthopaedic review of possible fracture", "Fracture flagged on X-ray", "soon", 2,
                      "Flagged fracture: clinical and orthopaedic review", flagged[0].get("model")))
    if module == "chest_ct":
        sizes = [f.get("diameter_mm") for f in findings if f.get("flag") and f.get("diameter_mm")]
        if sizes:
            d = max(sizes)
            if d > 8:
                out.append(_f("ct_followup", "Nodule work-up: CT at 3 months, PET-CT or tissue sampling",
                              f"Largest flagged nodule {d:.0f} mm", "soon", 21, FLEISCHNER, "monai"))
            elif d >= 6:
                out.append(_f("ct_followup", "Repeat chest CT in 6–12 months",
                              f"Largest flagged nodule {d:.0f} mm", "routine", 270, FLEISCHNER, "monai"))
        for k, m in meas.items():
            n, v = k.lower(), m.get("value") or 0
            unit = str(m.get("unit", "")).lower()
            if "volume" in n or "mm3" in unit or "left" in n or "right" in n:
                continue  # rules use the whole-lung LAA and the Agatston score, not volumes or per-side values
            if ("agatston" in n or "cac" in n or "calcium" in n) and v >= 100:
                out.append(_f("cardiology", "Cardiovascular risk review (statin discussion)",
                              f"Coronary calcium {v:.0f}", "routine", 60,
                              "ACC/AHA 2018-2019: CAC >= 100 favours statin therapy", m.get("model")))
            if ("emphysema" in n or "laa" in n) and v >= 6:
                out.append(_f("spirometry", "Spirometry / COPD assessment", f"Low-attenuation lung {v:.1f}%",
                              "routine", 90, "Emphysema on CT: assess lung function", m.get("model")))
    return out


def from_screening(result: dict) -> list[dict]:
    if result.get("decision") == "xray":
        return [_f("chest_xray", "Chest X-ray", "; ".join(result.get("reasons", [])), "soon", 3,
                   "WHO TB screening: four-symptom screen and risk groups")]
    return []
