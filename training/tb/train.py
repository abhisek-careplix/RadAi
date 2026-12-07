"""Train and evaluate CarePlix TB-head candidates on the NIH Shenzhen + Montgomery sets.

One candidate per frozen backbone, so each can pass or fail the engine's gates on its own:
  medsiglip  linear probe on MedSigLIP image embeddings   (core backbone)
  raddino    linear probe on RAD-DINO embeddings           (candidate backbone)
  xrv        linear probe on TorchXRayVision features      (candidate backbone)

Protocol (identical split for every candidate, fixed seed):
1. Hold out 20% as TEST, stratified by site x label, from the full manifest. Used once, at the end.
2. On the remaining 80% (DEV), 5-fold stratified CV picks the regularisation strength by out-of-fold AUC.
3. Threshold = highest threshold keeping DEV out-of-fold sensitivity >= 90% (WHO triage minimum).
4. Refit on all DEV; score TEST once (bootstrap AUC CI, Wilson sens/spec CIs, calibration).
5. External check: train on Shenzhen DEV only, test on all Montgomery images (different country/scanner).

Every run is logged to MLflow (experiment "careplix-tb-head") and registered as "careplix-tb-head-<variant>".
Writes training/tb/artifacts/tb_head_<variant>.joblib, tb_results_<variant>.json, tb_test_predictions.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold, train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

HERE = Path(__file__).resolve().parent
RADAI = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
from metrics import at_threshold, summary, threshold_for_sensitivity  # noqa: E402
from tracking import mlflow_run  # noqa: E402
from paths import ARTIFACTS_DIR, DATA_DIR  # noqa: E402

DATA = DATA_DIR / "tb"
ART = ARTIFACTS_DIR
SEED = 20261207
TARGET_SENS = 0.90
# Second, high-sensitivity operating point. Declared on 2026-12-07 before any MedSigLIP result existed
# (pre-specified for MedSigLIP; post-hoc for the RAD-DINO and XRV heads, whose test results were already seen).
HIGH_SENS = 0.95
GRID = (0.0005, 0.001, 0.003, 0.01, 0.03, 0.1, 0.3)
BACKBONE = {"medsiglip": "google/medsiglip-448", "raddino": "microsoft/rad-dino",
            "xrv": "torchxrayvision densenet121-res224-all"}


def manifest() -> list[dict]:
    with (DATA / "manifest.csv").open() as f:
        return list(csv.DictReader(f))


def features(variant: str, files: list[str]) -> np.ndarray | None:
    p = DATA / f"features_{variant}.npz"
    if not p.exists():
        return None
    z = np.load(p)
    xmap = dict(zip(z["files"].tolist(), z["x"]))
    smap = dict(zip(z["files"].tolist(), z["scores"])) if variant == "xrv" else None
    if any(f not in xmap for f in files):
        print(f"{variant}: features incomplete, skipping")
        return None
    if smap is not None:
        return np.stack([np.concatenate([xmap[f], smap[f]]) for f in files]).astype(np.float32)
    return np.stack([xmap[f] for f in files]).astype(np.float32)


def make(c: float):
    return make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=5000, class_weight="balanced"))


def oof(X, y, strata, c) -> np.ndarray:
    pred = np.zeros(len(y))
    for tr, va in StratifiedKFold(5, shuffle=True, random_state=SEED).split(X, strata):
        pred[va] = make(c).fit(X[tr], y[tr]).predict_proba(X[va])[:, 1]
    return pred


def train_variant(variant: str, X: np.ndarray, rows: list[dict], y, site, strata, dev, test) -> dict:
    grid = []
    for c in GRID:
        auc = roc_auc_score(y[dev], oof(X[dev], y[dev], strata[dev], c))
        grid.append({"C": c, "dev_oof_auc": round(float(auc), 4)})
    best = max(grid, key=lambda g: g["dev_oof_auc"])
    dev_oof = oof(X[dev], y[dev], strata[dev], best["C"])
    thr = threshold_for_sensitivity(y[dev], dev_oof, TARGET_SENS)
    thr_hi = threshold_for_sensitivity(y[dev], dev_oof, HIGH_SENS)
    final = make(best["C"]).fit(X[dev], y[dev])
    p_test = final.predict_proba(X[test])[:, 1]
    test_sum = summary(y[test], p_test, thr, probability=True)
    test_hi = at_threshold(y[test], p_test, thr_hi)
    by_site = {s: summary(y[test][site[test] == s], p_test[site[test] == s], thr) for s in sorted(set(site[test]))}

    sz = dev[site[dev] == "shenzhen"]
    mc = np.where(site == "montgomery")[0]
    m_sz = make(best["C"]).fit(X[sz], y[sz])
    sz_oof = oof(X[sz], y[sz], strata[sz], best["C"])
    thr_sz = threshold_for_sensitivity(y[sz], sz_oof, TARGET_SENS)
    p_mc = m_sz.predict_proba(X[mc])[:, 1]
    cross = {"train": f"Shenzhen dev (n={len(sz)})", "test": f"Montgomery all (n={len(mc)})",
             **summary(y[mc], p_mc, thr_sz),
             "at_high_sensitivity": at_threshold(y[mc], p_mc, threshold_for_sensitivity(y[sz], sz_oof, HIGH_SENS))}

    t, ct = test_sum["at_threshold"], cross["at_threshold"]
    print(f"{variant:10s} C={best['C']:<6} dev AUC {best['dev_oof_auc']:.4f} | TEST AUC {test_sum['auc']:.4f} "
          f"[{test_sum['auc_ci'][0]:.3f}-{test_sum['auc_ci'][1]:.3f}] sens {t['sensitivity']:.3f} "
          f"spec {t['specificity']:.3f} @ {thr:.3f} | external AUC {cross['auc']:.4f} "
          f"sens {ct['sensitivity']:.3f} spec {ct['specificity']:.3f}\n{'':10s} high-sens @ {thr_hi:.3f}: TEST sens "
          f"{test_hi['sensitivity']:.3f} spec {test_hi['specificity']:.3f} | external sens "
          f"{cross['at_high_sensitivity']['sensitivity']:.3f} spec {cross['at_high_sensitivity']['specificity']:.3f}")

    version = datetime.now(UTC).strftime(f"tb-head-{variant}-%Y%m%d")
    metrics = {"test_auc": round(test_sum["auc"], 4), "test_auc_ci": [round(v, 4) for v in test_sum["auc_ci"]],
               "test_sensitivity": round(t["sensitivity"], 4), "test_specificity": round(t["specificity"], 4),
               "test_n": test_sum["n"], "external_auc": round(cross["auc"], 4),
               "external_sensitivity": round(ct["sensitivity"], 4), "external_specificity": round(ct["specificity"], 4),
               "high_sens_test_sensitivity": round(test_hi["sensitivity"], 4),
               "high_sens_test_specificity": round(test_hi["specificity"], 4),
               "high_sens_external_sensitivity": round(cross["at_high_sensitivity"]["sensitivity"], 4),
               "high_sens_external_specificity": round(cross["at_high_sensitivity"]["specificity"], 4)}
    artifact = {
        "pipeline": final, "threshold": thr, "thresholds": {"standard": thr, "high_sensitivity": thr_hi},
        "version": version, "variant": variant, "backbone": BACKBONE[variant],
        "operating_point": f"≥{int(TARGET_SENS * 100)}% sensitivity on development data",
        "C": best["C"], "metrics": metrics,
        "trained_on": f"NIH Shenzhen + Montgomery TB CXR sets, {len(dev)} development images",
    }
    results = {"variant": variant, "backbone": BACKBONE[variant], "version": version, "seed": SEED,
               "selection_grid": grid, "selected": best, "threshold": thr,
               "thresholds": {"standard": thr, "high_sensitivity": thr_hi}, "test_at_high_sensitivity": test_hi,
               "high_sensitivity_prespecified": variant == "medsiglip",
               "dev_oof_at_threshold": at_threshold(y[dev], dev_oof, thr), "test": test_sum,
               "test_by_site": by_site, "external": cross}
    joblib.dump(artifact, ART / f"tb_head_{variant}.joblib")
    (ART / f"tb_results_{variant}.json").write_text(json.dumps(results, indent=1, default=float))

    with mlflow_run("careplix-tb-head", variant) as ml:
        if ml:
            ml.log_params({"variant": variant, "backbone": BACKBONE[variant], "C": best["C"], "seed": SEED,
                           "threshold": round(thr, 6), "target_sensitivity": TARGET_SENS,
                           "n_dev": len(dev), "n_test": len(test)})
            ml.log_metrics({"dev_oof_auc": best["dev_oof_auc"], **{k: v for k, v in metrics.items()
                                                                   if isinstance(v, (int, float))}})
            ml.log_artifact(str(ART / f"tb_results_{variant}.json"))
            try:
                import mlflow.sklearn

                mlflow.sklearn.log_model(final, name="model", registered_model_name=f"careplix-tb-head-{variant}")
            except Exception as e:  # noqa: BLE001 - registry is optional locally
                print(f"  (MLflow model registration skipped: {type(e).__name__}: {e})")
            results["mlflow_run_id"] = ml.active_run().info.run_id
    return {"p_test": p_test, "results": results}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", default="medsiglip,raddino,xrv")
    a = ap.parse_args()
    rows = manifest()
    files = [r["file"] for r in rows]
    y = np.array([int(r["label"]) for r in rows])
    site = np.array([r["source"] for r in rows])
    strata = np.array([f"{s}-{l}" for s, l in zip(site, y)])
    idx = np.arange(len(rows))
    dev, test = train_test_split(idx, test_size=0.20, stratify=strata, random_state=SEED)
    print(f"images {len(rows)} (TB {y.sum()}) · dev {len(dev)} · test {len(test)}")
    ART.mkdir(exist_ok=True)

    preds = {}
    for v in [s.strip() for s in a.variants.split(",") if s.strip()]:
        X = features(v, files)
        if X is None:
            print(f"{v}: no features yet (run extract_features.py --engines {v})")
            continue
        preds[v] = train_variant(v, X, rows, y, site, strata, dev, test)["p_test"]

    # Test predictions for every variant trained so far (merged with any earlier variants on disk).
    path = ART / "tb_test_predictions.csv"
    old = {}
    if path.exists():
        with path.open() as f:
            for r in csv.DictReader(f):
                old[r["file"]] = r
    cols = sorted({*preds, *[k for r in old.values() for k in r if k not in ("file", "source", "label")]})
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "source", "label", *cols])
        for j, i in enumerate(test):
            fn = rows[i]["file"]
            vals = [f"{preds[c][j]:.6f}" if c in preds else old.get(fn, {}).get(c, "") for c in cols]
            w.writerow([fn, rows[i]["source"], rows[i]["label"], *vals])
    split = {"seed": SEED, "dev": len(dev), "test": len(test), "n_images": len(rows), "n_tb": int(y.sum()),
             "test_files": [rows[i]["file"] for i in test]}
    (ART / "split.json").write_text(json.dumps(split, indent=1))
    print("wrote", ART)


if __name__ == "__main__":
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    main()
