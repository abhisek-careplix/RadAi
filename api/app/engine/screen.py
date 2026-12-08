"""CarePlix Engine, step 1 (Screen): who should get a chest X-ray.

Published rules decide first: the WHO four-symptom screen (any cough, fever, night sweats or weight loss; we
add coughing blood) and the risk groups WHO and India's NTEP screen with X-ray even without symptoms. The cough
model can change the outcome only once it passes its performance gate, and then only to ESCALATE: it can send a
person without symptoms to X-ray, or raise priority, never send someone with symptoms home. A health worker
makes the final call; the app suggests.
"""
from __future__ import annotations

import hashlib
import time
from datetime import UTC, datetime

import numpy as np

from .. import audio
from ..config import get_settings
from . import registry

SYMPTOMS = {"cough": "Cough", "fever": "Fever", "night_sweats": "Night sweats", "weight_loss": "Weight loss",
            "haemoptysis": "Coughing blood"}
RISKS = {"hiv": "Living with HIV", "contact": "Household contact of a person with TB",
         "prior_tb": "Treated for TB before", "diabetes": "Diabetes", "undernourished": "Undernourished",
         "smoker": "Smokes", "silica": "Mining or silica dust work"}
COUGH_HEADS = ("cough-clinical-head-hear", "cough-head-hear")
RULES = ("WHO consolidated guidelines on tuberculosis, Module 2: screening (2021) - four-symptom screen and "
         "risk groups; India NTEP active case finding vulnerable groups")


def clinical(intake: dict) -> dict:
    """Screening form -> the cough heads' clinical inputs (names match models.cough.CLINICAL)."""
    sy, rk = intake.get("symptoms") or {}, intake.get("risks") or {}

    def b(d, k):
        v = d.get(k)
        return None if v is None else int(bool(v))
    sex = (intake.get("sex") or "").lower()
    return {"age": intake.get("age"), "sex_male": 1 if sex == "male" else 0 if sex == "female" else None,
            "cough_weeks": sy.get("cough_weeks"), "fever": b(sy, "fever"), "night_sweats": b(sy, "night_sweats"),
            "weight_loss": b(sy, "weight_loss"), "haemoptysis": b(sy, "haemoptysis"), "prior_tb": b(rk, "prior_tb"),
            "smoked_last_week": b(rk, "smoker")}


def available_cough_heads() -> set[str]:
    if "hear" not in get_settings().enabled:
        return set()
    return {m for m in COUGH_HEADS if (p := registry.artifact_path(m)) is not None and p.exists()}


def score_cough(emb: np.ndarray, intake: dict) -> dict:
    """Every trained cough head scores the person; the registry picks which one may count."""
    from ..models import cough

    primary, shadows = registry.route("cough_screen", available_cough_heads())
    models = {}
    for a in ([primary] if primary else []) + shadows:
        try:
            p = cough.predict(registry.artifact_path(a.model), emb, clinical(intake))
            models[a.model] = {"name": a.name, "status": a.status, "performance_gate": a.performance.passed,
                               "licence_gate": a.licence.passed, **p}
        except Exception as e:  # noqa: BLE001
            models[a.model] = {"name": a.name, "state": "failed", "detail": f"{type(e).__name__}: {str(e)[:160]}"}
    counts = bool(primary and (primary.status == "production" if get_settings().engine_mode == "clinical"
                               else primary.performance.passed))
    reasons = (primary.performance.reasons + primary.licence.reasons) if primary else ["no trained cough model yet"]
    return {"models": models, "primary": primary.model if primary else None, "counts_in_decision": counts,
            "gate_reasons": reasons}


def run_cough(data: bytes, suffix: str, intake: dict) -> tuple[dict, np.ndarray | None]:
    """Recording -> quality gate -> HeAR embeddings per cough -> cough heads. Never invents a score."""
    from ..models import GPU_LOCK

    t0 = time.monotonic()
    x = audio.decode(data, suffix)
    q = audio.analyse(x)
    res: dict = {"quality": {k: v for k, v in q.items() if k != "segments"},
                 "audio_sha256": hashlib.sha256(data).hexdigest(), "embedding": None, "models": {}}
    if "hear" not in get_settings().enabled:
        res["embedding"] = {"state": "off", "detail": "HeAR is not enabled on this server"}
        return res, None
    if not q["segments"]:
        res["embedding"] = {"state": "skipped", "detail": "no coughs heard"}
        return res, None
    clips = np.stack([audio.fragment(x, s) for s, _ in q["segments"]])
    t = time.monotonic()
    try:
        from ..models import hear

        with GPU_LOCK:
            emb = hear.embed(clips)
    except Exception as e:  # noqa: BLE001
        msg = str(e).splitlines()[0][:200] if str(e) else ""
        if any(k in msg.lower() for k in ("gated", "401", "403", "restricted")):
            msg = "HeAR access denied: accept the HAI-DEF terms for google/hear-pytorch on Hugging Face"
        res["embedding"] = {"state": "failed", "detail": f"{type(e).__name__}: {msg}"}
        return res, None
    res["embedding"] = {"state": "completed", "model": "google/hear-pytorch", "coughs": len(clips),
                        "seconds": round(time.monotonic() - t, 2)}
    res.update(score_cough(emb, intake))
    res["seconds"] = round(time.monotonic() - t0, 2)
    return res, emb


def decide(intake: dict, cough_res: dict | None) -> dict:
    """The screening suggestion, with every reason spelled out."""
    reg = registry.registry()
    sy, rk = intake.get("symptoms") or {}, intake.get("risks") or {}
    present = [label for k, label in SYMPTOMS.items() if sy.get(k)]
    groups = [label for k, label in RISKS.items() if rk.get(k)]
    if (intake.get("age") or 0) >= 60:
        groups.append("Aged 60 or over")
    reasons, notes = [], []
    def lc(labels):  # sentence case without breaking acronyms (HIV, TB)
        return ", ".join(x[0].lower() + x[1:] for x in labels)
    if present:
        reasons.append("TB symptom: " + lc(present))
    if groups:
        reasons.append("Risk group: " + lc(groups))

    cough_flag, priority = None, None
    c = cough_res or {}
    if c.get("primary"):
        p = c["models"].get(c["primary"]) or {}
        if "score" in p:
            cough_flag = bool(p["flag"])
            if c.get("counts_in_decision"):
                if cough_flag and not reasons:
                    reasons.append("Cough analysis suggests TB")
                priority = "high" if cough_flag else "standard"
            else:
                notes.append("Cough analysis is research only (not yet validated): it did not change this "
                             "suggestion")
    elif c:
        notes.append("Cough analysis unavailable: " + (c.get("embedding") or {}).get("detail", "no trained model"))
    if c and not (c.get("quality") or {}).get("ok", True):
        notes.append("Cough recording: " + "; ".join(c["quality"]["reasons"]))

    xray = bool(reasons)
    return {
        "decision": "xray" if xray else "no_xray",
        "headline": "Chest X-ray recommended" if xray else "No X-ray needed now",
        "reasons": reasons or ["No TB symptoms and no risk group"],
        "advice": ("Refer for a chest X-ray today. If no X-ray is available, collect sputum for a rapid "
                   "molecular test." if xray else
                   "Return if a cough, fever, night sweats or weight loss start."),
        "priority": priority,
        "cough_flag": cough_flag,
        "notes": notes,
        "symptoms_present": present,
        "risk_groups": groups,
        "suggestion_only": True,
        "audit": {"engine_version": reg["engine"]["version"], "mode": get_settings().engine_mode,
                  "registry_digest": registry.registry_digest(), "rules": RULES,
                  "cough_model": c.get("primary"), "cough_counts": bool(c.get("counts_in_decision")),
                  "audio_sha256": c.get("audio_sha256"),
                  "at": datetime.now(UTC).isoformat(timespec="seconds")},
    }
