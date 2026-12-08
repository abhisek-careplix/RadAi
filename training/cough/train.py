"""Train and gate the CarePlix cough heads on CODA TB DREAM (HeAR embeddings + clinical answers).

Variants (each its own registry model and gates):
  hear            cough only: mean + std of the person's HeAR cough embeddings
  hear-clinical   the same + clinical answers the screening form collects
  clinical        clinical answers only: a BASELINE that shows what the cough adds (reported, never deployed)

Protocol, mirroring the TB heads (fixed seed, nothing tuned on the test set):
1. Hold out 20% of PEOPLE as TEST, stratified by TB status (and country when the table has one).
2. 5-fold CV on the rest picks regularisation by out-of-fold AUC.
3. Thresholds from development out-of-fold scores: >=90% sensitivity (standard), >=95% (high_sensitivity).
4. Refit on development, score TEST once: bootstrap AUC CI, Wilson CIs, calibration.
Population caveat: CODA enrolled adults with >= 2 weeks of cough at TB clinics (presumptive TB), not a
community screening population. The external check is CODA's withheld validation set, scored only via Synapse.

Writes $RADAI_ARTIFACTS_DIR/cough_head_<variant>.joblib, cough_results_<variant>.json and merges the engines
into accuracy.json (cough_head_<variant>, with gate_metrics for the engine's performance gate).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold, train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / "api"))
from metrics import at_threshold, summary, threshold_for_sensitivity  # noqa: E402
from paths import ACCURACY_PATH, ARTIFACTS_DIR, DATA_DIR  # noqa: E402
from tracking import mlflow_run  # noqa: E402

from app.models.cough import CLINICAL, features  # noqa: E402

SEED = 20261208
GRID = (0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0)
YES = {"1", "yes", "y", "true", "positive", "pos", "male", "m"}
NO = {"0", "no", "n", "false", "negative", "neg", "female", "f"}
# CODA data dictionary column -> screening form input. Verify against syn41743692 when access is granted.
CODA_COLUMNS = {"age": "age", "sex": "sex_male", "reported_cough_dur": "cough_weeks", "fever": "fever",
                "night_sweats": "night_sweats", "weight_loss": "weight_loss", "hemoptysis": "haemoptysis",
                "tb_prior": "prior_tb", "smoke_lweek": "smoked_last_week"}


def flag(v: str):
    v = (v or "").strip().lower()
    return 1.0 if v in YES else 0.0 if v in NO else np.nan


def num(v: str):
    try:
        return float(v)
    except (TypeError, ValueError):
        return np.nan


def load(npz: Path):
    z = np.load(npz, allow_pickle=False)
    with open(str(z["clinical_table"]), newline="") as f:
        table = {r["participant"]: r for r in ({k.strip().lower(): v for k, v in row.items()} for row in csv.DictReader(f))}
    missing = [c for c in CODA_COLUMNS if c not in next(iter(table.values()))]
    if missing:
        print(f"WARNING: clinical columns not found (left empty): {missing}")
    people = sorted(set(z["participant"].tolist()) & set(table))
    emb_by = {p: z["emb"][z["participant"] == p] for p in people}
    raw_dur = np.array([num(table[p].get("reported_cough_dur")) for p in people])
    days = np.nanmedian(raw_dur) > 20  # CODA reports cough duration in days; the form asks for weeks
    clin = []
    for p, d in zip(people, raw_dur):
        r = table[p]
        c = {dst: (flag(r.get(src)) if dst not in ("age", "cough_weeks") else num(r.get(src)))
             for src, dst in CODA_COLUMNS.items()}
        c["cough_weeks"] = d / 7 if days else d
        clin.append(c)
    y = np.array([1 if str(table[p]["tb_status"]).strip().lower() in YES else 0 for p in people])
    country = np.array([table[p].get("country", "") for p in people])
    print(f"{len(people)} people, {int(y.sum())} TB; cough duration unit: {'days -> weeks' if days else 'weeks'}")
    return people, emb_by, clin, y, country


def make(c: float):
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                         LogisticRegression(C=c, max_iter=5000, class_weight="balanced"))


def oof(X, y, strata, c):
    pred = np.zeros(len(y))
    for tr, va in StratifiedKFold(5, shuffle=True, random_state=SEED).split(X, strata):
        pred[va] = make(c).fit(X[tr], y[tr]).predict_proba(X[va])[:, 1]
    return pred


def matrix(variant, people, emb_by, clin):
    if variant == "clinical":
        from app.models.cough import clinical_vector

        return np.stack([clinical_vector(c) for c in clin])
    return np.stack([features(emb_by[p], c, with_clinical=variant == "hear-clinical") for p, c in zip(people, clin)])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", default="hear,hear-clinical,clinical")
    a = ap.parse_args()
    people, emb_by, clin, y, country = load(DATA_DIR / "cough" / "hear_coda.npz")
    strata = np.array([f"{c}|{t}" for c, t in zip(country, y)])
    idx = np.arange(len(y))
    dev, test = train_test_split(idx, test_size=0.2, random_state=SEED, stratify=strata)
    acc = json.loads(ACCURACY_PATH.read_text()) if ACCURACY_PATH.exists() else {"engines": {}}
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

    for variant in [v.strip() for v in a.variants.split(",") if v.strip()]:
        X = matrix(variant, people, emb_by, clin).astype(np.float32)
        grid = [{"C": c, "dev_oof_auc": round(float(roc_auc_score(y[dev], oof(X[dev], y[dev], strata[dev], c))), 4)}
                for c in GRID]
        best = max(grid, key=lambda g: g["dev_oof_auc"])
        dev_oof = oof(X[dev], y[dev], strata[dev], best["C"])
        thr, thr_hi = (threshold_for_sensitivity(y[dev], dev_oof, s) for s in (0.90, 0.95))
        final = make(best["C"]).fit(X[dev], y[dev])
        p = final.predict_proba(X[test])[:, 1]
        test_sum = summary(y[test], p, thr, probability=True)
        hi = at_threshold(y[test], p, thr_hi)
        t = test_sum["at_threshold"]
        print(f"{variant:14s} C={best['C']:<6} dev AUC {best['dev_oof_auc']:.3f} | TEST AUC {test_sum['auc']:.3f} "
              f"[{test_sum['auc_ci'][0]:.3f}-{test_sum['auc_ci'][1]:.3f}] sens {t['sensitivity']:.3f} spec "
              f"{t['specificity']:.3f} | high-sens: sens {hi['sensitivity']:.3f} spec {hi['specificity']:.3f}",
              flush=True)
        version = datetime.now(UTC).strftime(f"cough-head-{variant}-%Y%m%d")
        gm = {"standard": {"test_auc": test_sum["auc"], "test_sensitivity": t["sensitivity"],
                           "test_specificity": t["specificity"]},
              "high_sensitivity": {"test_auc": test_sum["auc"], "test_sensitivity": hi["sensitivity"],
                                   "test_specificity": hi["specificity"]}}
        trained_on = f"CODA TB DREAM solicited coughs, {len(dev)} development participants (presumptive TB, 7 countries)"
        results = {"variant": variant, "version": version, "seed": SEED, "selection_grid": grid, "selected": best,
                   "thresholds": {"standard": thr, "high_sensitivity": thr_hi}, "test": test_sum,
                   "test_at_high_sensitivity": hi, "trained_on": trained_on, "n_people": len(y),
                   "population": "adults with >= 2 weeks of cough at TB clinics (presumptive TB)"}
        (ARTIFACTS_DIR / f"cough_results_{variant}.json").write_text(json.dumps(results, indent=1, default=float))
        label = {"hear": "CarePlix cough head · HeAR", "hear-clinical": "CarePlix cough + clinical head · HeAR",
                 "clinical": "Clinical answers only (baseline, not deployed)"}[variant]
        acc["engines"][f"cough_head_{variant}"] = {
            "label": label, "coverage": f"{len(test)} held-out people", **test_sum,
            "high_sensitivity": {**hi, "threshold": thr_hi}, "version": version, "dataset": "CODA TB DREAM",
            "population": results["population"], "gate_metrics": gm}
        if variant != "clinical":
            joblib.dump({"pipeline": final, "threshold": thr, "thresholds": {"standard": thr, "high_sensitivity": thr_hi},
                         "version": version, "variant": variant, "with_clinical": variant == "hear-clinical",
                         "clinical_fields": list(CLINICAL), "metrics": gm["high_sensitivity"], "trained_on": trained_on},
                        ARTIFACTS_DIR / f"cough_head_{variant}.joblib")
        with mlflow_run("careplix-cough-head", version) as mlf:
            if mlf:
                mlf.log_params({"variant": variant, "C": best["C"], "seed": SEED, "n_dev": len(dev), "n_test": len(test)})
                mlf.log_metrics({"test_auc": test_sum["auc"], "test_sens_hi": hi["sensitivity"],
                                 "test_spec_hi": hi["specificity"]})
    acc["generated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    ACCURACY_PATH.write_text(json.dumps(acc, indent=1, default=float))
    print(f"accuracy report updated: {ACCURACY_PATH}")


if __name__ == "__main__":
    main()
