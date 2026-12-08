"""CarePlix cough heads: logistic probes on frozen HeAR embeddings, trained by training/cough/train.py.

Two variants, each its own registry model with its own gates:
  hear           cough only: mean + standard deviation of the person's per-cough HeAR embeddings
  hear-clinical  the same plus the clinical answers a health worker collects (age, sex, symptoms, history)

`features()` is the single definition of the model input, imported by training, so the screen and the
training run can never drift apart.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np

# Clinical inputs shared by the CODA TB data dictionary and the CarePlix screening form.
CLINICAL = ("age", "sex_male", "cough_weeks", "fever", "night_sweats", "weight_loss", "haemoptysis", "prior_tb",
            "smoked_last_week")


class CoughHeadMissing(RuntimeError):
    pass


@lru_cache
def artifact(path: Path) -> dict:
    import joblib

    if not path.exists():
        raise CoughHeadMissing(f"Cough head not trained yet ({path.name}): needs the CODA TB cough data")
    return joblib.load(path)


def clinical_vector(c: dict) -> np.ndarray:
    def f(k):
        v = c.get(k)
        return float(v) if v is not None else np.nan
    return np.array([f(k) for k in CLINICAL], np.float32)


def features(emb: np.ndarray, clinical: dict | None = None, with_clinical: bool = False) -> np.ndarray:
    """Per-person input: [mean(512) | std(512)] of cough embeddings, optionally + clinical answers."""
    emb = np.asarray(emb, np.float32)
    v = np.concatenate([emb.mean(0), emb.std(0)])
    if with_clinical:
        v = np.concatenate([v, clinical_vector(clinical or {})])
    return v


def predict(path: Path, emb: np.ndarray, clinical: dict | None, operating_point: str = "high_sensitivity") -> dict:
    a = artifact(path)
    x = features(emb, clinical, a.get("with_clinical", False))
    p = float(a["pipeline"].predict_proba(x[None, :])[0, 1])
    thr = float(a.get("thresholds", {}).get(operating_point, a["threshold"]))
    return {"score": p, "threshold": thr, "operating_point": operating_point, "flag": p >= thr,
            "version": a.get("version", ""), "variant": a.get("variant", ""), "metrics": a.get("metrics", {}),
            "trained_on": a.get("trained_on", "")}
