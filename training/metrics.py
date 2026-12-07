"""Diagnostic-accuracy metrics with confidence intervals, shared by training and evaluation."""
from __future__ import annotations

import math

import numpy as np
from sklearn.metrics import roc_auc_score, roc_curve

# WHO target product profile for a TB triage (screening) test.
WHO_TRIAGE = {"minimal": {"sensitivity": 0.90, "specificity": 0.70},
              "optimal": {"sensitivity": 0.95, "specificity": 0.80}}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def auc_ci(y: np.ndarray, s: np.ndarray, n_boot: int = 2000, seed: int = 0) -> tuple[float, float, float]:
    y, s = np.asarray(y), np.asarray(s, dtype=float)
    auc = roc_auc_score(y, s)
    rng = np.random.default_rng(seed)
    pos, neg = np.where(y == 1)[0], np.where(y == 0)[0]
    boots = []
    for _ in range(n_boot):  # stratified bootstrap keeps class balance
        idx = np.concatenate([rng.choice(pos, len(pos)), rng.choice(neg, len(neg))])
        boots.append(roc_auc_score(y[idx], s[idx]))
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return float(auc), float(lo), float(hi)


def at_threshold(y: np.ndarray, s: np.ndarray, thr: float) -> dict:
    y, s = np.asarray(y), np.asarray(s, dtype=float)
    pred = s >= thr
    tp = int(((pred == 1) & (y == 1)).sum())
    fn = int(((pred == 0) & (y == 1)).sum())
    tn = int(((pred == 0) & (y == 0)).sum())
    fp = int(((pred == 1) & (y == 0)).sum())
    sens, spec = tp / max(tp + fn, 1), tn / max(tn + fp, 1)
    ppv = tp / (tp + fp) if tp + fp else float("nan")
    npv = tn / (tn + fn) if tn + fn else float("nan")
    return {
        "threshold": float(thr), "tp": tp, "fn": fn, "tn": tn, "fp": fp,
        "sensitivity": sens, "sensitivity_ci": wilson(tp, tp + fn),
        "specificity": spec, "specificity_ci": wilson(tn, tn + fp),
        "ppv": ppv, "npv": npv, "accuracy": (tp + tn) / len(y),
        "meets_who_minimal": sens >= WHO_TRIAGE["minimal"]["sensitivity"]
        and spec >= WHO_TRIAGE["minimal"]["specificity"],
    }


def threshold_for_sensitivity(y: np.ndarray, s: np.ndarray, target: float) -> float:
    """Highest threshold whose sensitivity is still >= target (maximises specificity at that sensitivity)."""
    fpr, tpr, thr = roc_curve(y, s)
    ok = np.where(tpr >= target)[0]
    t = thr[ok[0]]
    return float(min(t, 1.0)) if np.isfinite(t) else 1.0


def spec_at_sens(y: np.ndarray, s: np.ndarray, target: float) -> float:
    fpr, tpr, _ = roc_curve(y, s)
    ok = tpr >= target
    return float(1 - fpr[ok].min()) if ok.any() else float("nan")


def calibration(y: np.ndarray, p: np.ndarray, bins: int = 10) -> dict:
    y, p = np.asarray(y), np.clip(np.asarray(p, dtype=float), 0, 1)
    edges = np.linspace(0, 1, bins + 1)
    ece, table = 0.0, []
    for i in range(bins):
        m = (p >= edges[i]) & ((p < edges[i + 1]) if i < bins - 1 else (p <= 1))
        if m.sum():
            conf, acc = p[m].mean(), y[m].mean()
            ece += m.mean() * abs(conf - acc)
            table.append({"bin": f"{edges[i]:.1f}-{edges[i + 1]:.1f}", "n": int(m.sum()),
                          "mean_predicted": float(conf), "observed_rate": float(acc)})
    return {"brier": float(np.mean((p - y) ** 2)), "ece": float(ece), "table": table}


def roc_points(y: np.ndarray, s: np.ndarray, n: int = 60) -> list[list[float]]:
    fpr, tpr, _ = roc_curve(y, s)
    idx = np.unique(np.linspace(0, len(fpr) - 1, min(n, len(fpr))).astype(int))
    return [[round(float(fpr[i]), 4), round(float(tpr[i]), 4)] for i in idx]


def summary(y, s, thr: float | None = None, probability: bool = False) -> dict:
    y, s = np.asarray(y), np.asarray(s, dtype=float)
    auc, lo, hi = auc_ci(y, s)
    out = {"n": int(len(y)), "positives": int(y.sum()), "auc": auc, "auc_ci": [lo, hi],
           "spec_at_90_sens": spec_at_sens(y, s, 0.90), "spec_at_95_sens": spec_at_sens(y, s, 0.95),
           "roc": roc_points(y, s)}
    if thr is not None:
        out["at_threshold"] = at_threshold(y, s, thr)
    if probability:
        out["calibration"] = calibration(y, s)
    return out
