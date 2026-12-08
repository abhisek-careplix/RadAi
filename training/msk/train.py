"""Train and evaluate the CarePlix fracture heads on FracAtlas, and benchmark the open YOLO localiser on the
same held-out images.

Engines (one split, fixed seed, nothing tuned on the test set):
  head raddino    logistic probe on RAD-DINO embeddings (1536-d)
  head medsiglip  logistic probe on MedSigLIP embeddings (1152-d)
  head concat     logistic probe on both (2688-d)
  yolo            YOLOv8s fracture detector (RuiyangJu, trained on GRAZPEDWRI-DX paediatric wrist):
                  EXTERNAL for FracAtlas. Image-level score = max fracture-box confidence.

Protocol (mirrors training/tb/train.py):
1. Hold out 20% of FracAtlas as TEST, stratified by fractured x body part. Used once, at the end.
2. On the remaining 80% (DEV), 5-fold stratified CV picks the regularisation strength by out-of-fold AUC.
3. Thresholds from DEV out-of-fold scores: standard = highest threshold keeping sensitivity >= 90%,
   high_sensitivity = >= 95%. For YOLO, which never saw FracAtlas, the same rule is applied to its DEV scores,
   and ultralytics' default 0.25 box threshold is reported too.
4. Refit on all DEV; score TEST once: bootstrap AUC CI, Wilson sens/spec CIs, calibration, per-body-part AUC.
5. Head vs YOLO: paired stratified bootstrap of the AUC difference on TEST. YOLO localisation on TEST: AP@0.5
   and box recall against the FracAtlas boxes.
6. Near-duplicate check: FracAtlas has no patient ids, so TEST images may share a patient with DEV. Each TEST
   image's nearest DEV neighbour (centred RAD-DINO cosine) is reported, and AUCs are recomputed without the
   TEST images that have a near-identical DEV neighbour.

Logged to MLflow (experiment "careplix-fracture-head"; heads registered as
"careplix-fracture-head-<variant>").
Writes $RADAI_ARTIFACTS_DIR/fracture_head_<variant>.joblib, fracture_results_<variant>.json,
fracture_results_yolo.json, fracture_test_predictions.csv, fracture_split.json, and the summary benchmark
training/eval/benchmarks/fracatlas.json (no per-image data).

Usage: python train.py [--variants raddino,medsiglip,concat] [--time-e2e 20]
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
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
sys.path.insert(0, str(RADAI / "api"))
from app.models.fracture import BACKBONES, YOLO_LICENCE, YOLO_MODEL, features  # noqa: E402
from metrics import at_threshold, summary, threshold_for_sensitivity  # noqa: E402
from paths import ARTIFACTS_DIR, DATA_DIR  # noqa: E402
from tracking import mlflow_run  # noqa: E402

DATA = DATA_DIR / "fracatlas"
ART = ARTIFACTS_DIR
SUMMARY = RADAI / "training" / "eval" / "benchmarks" / "fracatlas.json"
BUCKET = "gs://careplix-labs-radai-models"
SEED = 20261209
TARGET_SENS = 0.90
HIGH_SENS = 0.95  # both operating points declared before any FracAtlas result existed
GRID = (0.0003, 0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0)
YOLO_DEFAULT_CONF = 0.25
MIN_CLASS = 5  # per-body-part AUC only when the subgroup has >= 5 fractured and >= 5 non-fractured images
NEAR_DUP = 0.95  # centred RAD-DINO cosine treated as "near-identical" (fixed before looking at AUCs)
BACKBONE = {
    "raddino": "microsoft/rad-dino",
    "medsiglip": "google/medsiglip-448",
    "concat": "microsoft/rad-dino + google/medsiglip-448",
}
BACKBONE_LICENCE = {
    "raddino": "RAD-DINO: MIT (model card: research use only, not for clinical practice)",
    "medsiglip": "MedSigLIP: Health AI Developer Foundations terms of use",
    "concat": "RAD-DINO MIT (research use) + MedSigLIP HAI-DEF terms",
}


def r4(v):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else round(float(v), 4)


def manifest() -> list[dict]:
    with (DATA / "manifest.csv").open() as f:
        return list(csv.DictReader(f))


def load_backbone(name: str, files: list[str]) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """(embeddings, seconds per image, torch threads per image) in manifest order."""
    p = DATA / f"features_{name}.npz"
    if not p.exists():
        return None
    z = np.load(p, allow_pickle=False)
    keys = z["files"].tolist()
    xmap = dict(zip(keys, z["x"]))
    smap = dict(zip(keys, z["seconds"])) if "seconds" in z else {}
    tmap = dict(zip(keys, z["threads"])) if "threads" in z else {}
    if any(f not in xmap for f in files):
        print(f"{name}: features incomplete ({len(xmap)}/{len(files)})")
        return None
    return (
        np.stack([xmap[f] for f in files]).astype(np.float32),
        np.array([smap.get(f, np.nan) for f in files], float),
        np.array([tmap.get(f, -1) for f in files], int),
    )


def design(variant: str, emb: dict[str, np.ndarray]) -> np.ndarray:
    """Model input built with the API's own features() so training and serving cannot drift."""
    n = len(next(iter(emb.values())))
    return np.stack([features(variant, {b: emb[b][i] for b in BACKBONES[variant]}) for i in range(n)])


def make(c: float):
    return make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=5000, class_weight="balanced"))


def oof(X, y, strata, c) -> np.ndarray:
    pred = np.zeros(len(y))
    for tr, va in StratifiedKFold(5, shuffle=True, random_state=SEED).split(X, strata):
        pred[va] = make(c).fit(X[tr], y[tr]).predict_proba(X[va])[:, 1]
    return pred


def by_part(y, s, part, thr) -> dict:
    out = {}
    for p in sorted(set(part)):
        m = part == p
        n_pos, n_neg = int(y[m].sum()), int((1 - y[m]).sum())
        row = {"n": int(m.sum()), "positives": n_pos}
        if n_pos >= MIN_CLASS and n_neg >= MIN_CLASS:
            sm = summary(y[m], s[m], thr)
            t = sm["at_threshold"]
            row.update(
                {
                    "auc": r4(sm["auc"]),
                    "auc_ci": [r4(v) for v in sm["auc_ci"]],
                    "sensitivity": r4(t["sensitivity"]),
                    "sensitivity_ci": [r4(v) for v in t["sensitivity_ci"]],
                    "specificity": r4(t["specificity"]),
                    "specificity_ci": [r4(v) for v in t["specificity_ci"]],
                }
            )
        else:
            row.update({"auc": None, "reason": f"fewer than {MIN_CLASS} fractured or non-fractured images"})
        out[p] = row
    return out


def op_point(t: dict) -> dict:
    return {
        "threshold": r4(t["threshold"]),
        "sensitivity": r4(t["sensitivity"]),
        "sensitivity_ci": [r4(v) for v in t["sensitivity_ci"]],
        "specificity": r4(t["specificity"]),
        "specificity_ci": [r4(v) for v in t["specificity_ci"]],
        "ppv": r4(t["ppv"]),
        "npv": r4(t["npv"]),
        "tp": t["tp"],
        "fn": t["fn"],
        "tn": t["tn"],
        "fp": t["fp"],
    }


def timing(sec: np.ndarray, threads: np.ndarray, what: str) -> dict:
    """Per-image seconds during extraction, by torch thread count (batch-job timing on a shared VM)."""
    out = {"what": what, "hardware": "GCP n2-standard-16 (Cascade Lake), CPU only, shared with other jobs "
           "(load average 20-40 during extraction), so these are pessimistic"}
    for t in sorted(set(threads.tolist())):
        s = sec[(threads == t) & np.isfinite(sec)]
        if len(s):
            out[f"{t}_thread" if t == 1 else f"{t}_threads"] = {
                "n": int(len(s)), "median_s": r4(np.median(s)), "p90_s": r4(np.percentile(s, 90))}
    return out


def paired_auc_diff(y, a, b, n_boot: int = 2000, seed: int = 0) -> dict:
    """AUC(a) - AUC(b) on the same images, stratified bootstrap CI."""
    y = np.asarray(y)
    d = roc_auc_score(y, a) - roc_auc_score(y, b)
    rng = np.random.default_rng(seed)
    pos, neg = np.where(y == 1)[0], np.where(y == 0)[0]
    boots = []
    for _ in range(n_boot):
        i = np.concatenate([rng.choice(pos, len(pos)), rng.choice(neg, len(neg))])
        boots.append(roc_auc_score(y[i], a[i]) - roc_auc_score(y[i], b[i]))
    boots = np.array(boots)
    lo, hi = np.percentile(boots, [2.5, 97.5])
    p = 2 * min((boots <= 0).mean(), (boots >= 0).mean())
    return {"auc_difference": r4(d), "ci": [r4(lo), r4(hi)], "bootstrap_p_two_sided": r4(min(p, 1.0))}


# ---------------------------------------------------------------------------------------------------- heads
def train_variant(variant, X, rows, y, part, strata, dev, test, secs) -> dict:
    grid = []
    for c in GRID:
        auc = roc_auc_score(y[dev], oof(X[dev], y[dev], strata[dev], c))
        grid.append({"C": c, "dev_oof_auc": round(float(auc), 4)})
    best = max(grid, key=lambda g: g["dev_oof_auc"])
    dev_oof = oof(X[dev], y[dev], strata[dev], best["C"])
    thr = threshold_for_sensitivity(y[dev], dev_oof, TARGET_SENS)
    thr_hi = threshold_for_sensitivity(y[dev], dev_oof, HIGH_SENS)
    final = make(best["C"]).fit(X[dev], y[dev])
    t0 = time.perf_counter()
    p_test = final.predict_proba(X[test])[:, 1]
    head_ms = (time.perf_counter() - t0) * 1000 / len(test)
    test_sum = summary(y[test], p_test, thr, probability=True)
    test_hi = at_threshold(y[test], p_test, thr_hi)
    parts = by_part(y[test], p_test, part[test], thr)
    t = test_sum["at_threshold"]
    print(
        f"{variant:10s} C={best['C']:<6} dev AUC {best['dev_oof_auc']:.4f} | TEST AUC {test_sum['auc']:.4f} "
        f"[{test_sum['auc_ci'][0]:.3f}-{test_sum['auc_ci'][1]:.3f}] sens {t['sensitivity']:.3f} "
        f"spec {t['specificity']:.3f} @ {thr:.3f} | high-sens @ {thr_hi:.3f}: "
        f"sens {test_hi['sensitivity']:.3f} spec {test_hi['specificity']:.3f}",
        flush=True,
    )

    version = datetime.now(UTC).strftime(f"fracture-head-{variant}-%Y%m%d")
    metrics = {
        "test_auc": round(test_sum["auc"], 4),
        "test_auc_ci": [round(v, 4) for v in test_sum["auc_ci"]],
        "test_sensitivity": round(t["sensitivity"], 4),
        "test_specificity": round(t["specificity"], 4),
        "test_n": test_sum["n"],
        "test_positives": test_sum["positives"],
        "high_sens_test_sensitivity": round(test_hi["sensitivity"], 4),
        "high_sens_test_specificity": round(test_hi["specificity"], 4),
        "dev_oof_auc": best["dev_oof_auc"],
        "test_brier": round(test_sum["calibration"]["brier"], 4),
        "test_ece": round(test_sum["calibration"]["ece"], 4),
    }
    artifact = {
        "pipeline": final,
        "threshold": thr,
        "thresholds": {"standard": thr, "high_sensitivity": thr_hi},
        "version": version,
        "variant": variant,
        "backbone": BACKBONE[variant],
        "features": list(BACKBONES[variant]),
        "operating_point": f"≥{int(TARGET_SENS * 100)}% sensitivity on development data",
        "C": best["C"],
        "seed": SEED,
        "metrics": metrics,
        "trained_on": f"FracAtlas v7 (figshare 22363012, CC BY 4.0), {len(dev)} development images",
    }
    results = {
        "variant": variant,
        "backbone": BACKBONE[variant],
        "version": version,
        "seed": SEED,
        "selection_grid": grid,
        "selected": best,
        "threshold": thr,
        "thresholds": {"standard": thr, "high_sensitivity": thr_hi},
        "test_at_high_sensitivity": test_hi,
        "dev_oof_at_threshold": at_threshold(y[dev], dev_oof, thr),
        "test": test_sum,
        "test_by_body_part": parts,
    }
    ART.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, ART / f"fracture_head_{variant}.joblib")
    (ART / f"fracture_results_{variant}.json").write_text(json.dumps(results, indent=1, default=float))

    with mlflow_run("careplix-fracture-head", variant) as ml:
        if ml:
            ml.log_params(
                {
                    "variant": variant,
                    "backbone": BACKBONE[variant],
                    "C": best["C"],
                    "seed": SEED,
                    "threshold": round(thr, 6),
                    "threshold_high_sensitivity": round(thr_hi, 6),
                    "target_sensitivity": TARGET_SENS,
                    "n_dev": len(dev),
                    "n_test": len(test),
                    "dataset": "FracAtlas v7",
                }
            )
            ml.log_metrics({k: v for k, v in metrics.items() if isinstance(v, (int, float))})
            ml.log_artifact(str(ART / f"fracture_results_{variant}.json"))
            try:
                import mlflow.sklearn

                mlflow.sklearn.log_model(
                    final, name="model", registered_model_name=f"careplix-fracture-head-{variant}"
                )
            except Exception as e:  # noqa: BLE001 - registry is optional
                print(f"  (MLflow model registration skipped: {type(e).__name__}: {e})")
            results["mlflow_run_id"] = ml.active_run().info.run_id

    engine = {
        "type": "CarePlix fracture head (logistic probe on frozen embeddings)",
        "variant": variant,
        "backbone": BACKBONE[variant],
        "backbone_licence": BACKBONE_LICENCE[variant],
        "version": version,
        "artifact": f"{BUCKET}/artifacts/fracture_head_{variant}.joblib",
        "selected_C": best["C"],
        "dev_oof_auc": best["dev_oof_auc"],
        "n": test_sum["n"],
        "positives": test_sum["positives"],
        "auc": r4(test_sum["auc"]),
        "auc_ci": [r4(v) for v in test_sum["auc_ci"]],
        "spec_at_90_sens": r4(test_sum["spec_at_90_sens"]),
        "spec_at_95_sens": r4(test_sum["spec_at_95_sens"]),
        "operating_points": {
            "standard (dev OOF sensitivity >= 90%)": op_point(test_sum["at_threshold"]),
            "high_sensitivity (dev OOF sensitivity >= 95%)": op_point(test_hi),
        },
        "calibration": {
            "brier": r4(test_sum["calibration"]["brier"]),
            "ece": r4(test_sum["calibration"]["ece"]),
        },
        "by_body_part": parts,
        "timing": {"head_ms_per_image": round(head_ms, 3), "backbones": secs},
    }
    return {"p_test": p_test, "engine": engine, "results": results}


# ----------------------------------------------------------------------------------------------------- YOLO
def iou(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def localisation(rows, idx, det, gt) -> dict:
    """AP@0.5 (VOC all-point) over the TEST images; box recall and image hit rate at the default threshold."""
    files = [rows[i]["file"] for i in idx]
    gts = {f: gt.get(rows[i]["image_id"], []) for f, i in zip(files, idx)}
    n_gt = sum(map(len, gts.values()))
    dets = sorted(((b[4], f, b[:4]) for f in files for b in det[f]["boxes"]), key=lambda d: -d[0])
    used = {f: [False] * len(g) for f, g in gts.items()}
    tp = np.zeros(len(dets))
    for k, (_, f, b) in enumerate(dets):
        ious = [iou(b, g) for g in gts[f]]
        j = int(np.argmax(ious)) if ious else -1
        if j >= 0 and ious[j] >= 0.5 and not used[f][j]:
            used[f][j] = True
            tp[k] = 1
    ctp, cfp = np.cumsum(tp), np.cumsum(1 - tp)
    rec = ctp / max(n_gt, 1)
    prec = ctp / np.maximum(ctp + cfp, 1e-9)
    mrec = np.concatenate([[0], rec, [1]])
    mpre = np.concatenate([[0], prec, [0]])
    for i in range(len(mpre) - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])
    ap = float(np.sum((mrec[1:] - mrec[:-1]) * mpre[1:]))

    def recall(thr_iou):
        hit_boxes, hit_imgs, n_imgs = 0, 0, 0
        for f, g in gts.items():
            if not g:
                continue
            n_imgs += 1
            pred = [b[:4] for b in det[f]["boxes"] if b[4] >= YOLO_DEFAULT_CONF]
            hits = [any(iou(p, gb) >= thr_iou for p in pred) for gb in g]
            hit_boxes += sum(hits)
            hit_imgs += any(hits)
        return {
            "box_recall": r4(hit_boxes / max(n_gt, 1)),
            "image_hit_rate": r4(hit_imgs / max(n_imgs, 1)),
            "fractured_images": n_imgs,
        }

    return {
        "ap50": r4(ap),
        "gt_boxes": n_gt,
        "detections_scored": len(dets),
        f"at_conf_{YOLO_DEFAULT_CONF}_iou_0.5": recall(0.5),
        f"at_conf_{YOLO_DEFAULT_CONF}_iou_0.25": recall(0.25),
        "note": "FracAtlas boxes vs boxes from a model trained on another dataset's box convention",
    }


def eval_yolo(rows, y, part, dev, test) -> dict | None:
    p = DATA / "yolo_detections.json"
    if not p.exists():
        print("yolo: no detections yet (run extract_features.py --engines yolo)")
        return None
    det = json.loads(p.read_text())
    files = [r["file"] for r in rows]
    if any(f not in det for f in files):
        print(f"yolo: detections incomplete ({len(det)}/{len(files)})")
        return None
    s = np.array([det[f]["score"] for f in files])
    sec = np.array([det[f]["seconds"] for f in files], float)
    sec_threads = np.array([det[f].get("threads", 1) for f in files], int)
    gt = json.loads((DATA / "boxes.json").read_text())
    thr = threshold_for_sensitivity(y[dev], s[dev], TARGET_SENS)
    thr_hi = threshold_for_sensitivity(y[dev], s[dev], HIGH_SENS)
    test_sum = summary(y[test], s[test], YOLO_DEFAULT_CONF)
    all_sum = summary(y, s, YOLO_DEFAULT_CONF)
    loc = localisation(rows, test, det, gt)
    print(
        f"yolo       TEST AUC {test_sum['auc']:.4f} "
        f"[{test_sum['auc_ci'][0]:.3f}-{test_sum['auc_ci'][1]:.3f}] | "
        f"all-images AUC {all_sum['auc']:.4f} | AP50 {loc['ap50']}",
        flush=True,
    )
    engine = {
        "type": "external open detector (not trained on FracAtlas)",
        "model": YOLO_MODEL,
        "weights": f"{BUCKET}/plain/fracture-yolov8/best.pt",
        "source": "https://github.com/RuiyangJu/Bone_Fracture_Detection_YOLOv8/releases/tag/Trained_model "
        "(yolov8s_640sz_SGD)",
        "citation": "Ju R-Y, Cai W. Fracture detection in pediatric wrist trauma X-ray images using YOLOv8 "
        "algorithm. Sci Rep 13, 20077 (2023). doi:10.1038/s41598-023-47460-7",
        "licence": YOLO_LICENCE,
        "image_score": "max 'fracture' box confidence (conf >= 0.001; 0 when no box)",
        "n": test_sum["n"],
        "positives": test_sum["positives"],
        "auc": r4(test_sum["auc"]),
        "auc_ci": [r4(v) for v in test_sum["auc_ci"]],
        "spec_at_90_sens": r4(test_sum["spec_at_90_sens"]),
        "spec_at_95_sens": r4(test_sum["spec_at_95_sens"]),
        "operating_points": {
            f"default box confidence {YOLO_DEFAULT_CONF}": op_point(test_sum["at_threshold"]),
            "dev-calibrated standard (dev sensitivity >= 90%)": op_point(at_threshold(y[test], s[test], thr)),
            "dev-calibrated high_sensitivity (dev sensitivity >= 95%)": op_point(
                at_threshold(y[test], s[test], thr_hi)
            ),
        },
        "by_body_part": by_part(y[test], s[test], part[test], YOLO_DEFAULT_CONF),
        "all_images": {
            "n": all_sum["n"],
            "positives": all_sum["positives"],
            "auc": r4(all_sum["auc"]),
            "auc_ci": [r4(v) for v in all_sum["auc_ci"]],
            f"at_conf_{YOLO_DEFAULT_CONF}": op_point(all_sum["at_threshold"]),
            "by_body_part": by_part(y, s, part, YOLO_DEFAULT_CONF),
            "note": "all 4,083 FracAtlas images are external to this model",
        },
        "localisation_test": loc,
        "timing": timing(sec, sec_threads, "YOLO predict at imgsz 640 incl. letterbox + NMS"),
    }
    results = {
        **engine,
        "test_summary": test_sum,
        "all_images_summary": all_sum,
        "thresholds": {"default": YOLO_DEFAULT_CONF, "standard": thr, "high_sensitivity": thr_hi},
    }
    (ART / "fracture_results_yolo.json").write_text(json.dumps(results, indent=1, default=float))
    with mlflow_run("careplix-fracture-head", "yolo-external") as ml:
        if ml:
            ml.log_params({"model": YOLO_MODEL, "image_score": "max fracture box conf", "seed": SEED})
            ml.log_metrics(
                {
                    "test_auc": test_sum["auc"],
                    "all_images_auc": all_sum["auc"],
                    "test_ap50": loc["ap50"] or 0.0,
                }
            )
            ml.log_artifact(str(ART / "fracture_results_yolo.json"))
    return {"p_test": s[test], "s": s, "engine": engine}


# ------------------------------------------------------------------------------------------- near duplicates
def near_duplicates(Xr, y, dev, test, preds: dict) -> dict:
    mu = Xr[dev].mean(0)
    a = Xr[test] - mu
    b = Xr[dev] - mu
    a /= np.linalg.norm(a, axis=1, keepdims=True)
    b /= np.linalg.norm(b, axis=1, keepdims=True)
    nn = (a @ b.T).max(1)
    keep = nn < NEAR_DUP
    out = {
        "method": "nearest DEV neighbour of each TEST image, cosine of dev-mean-centred RAD-DINO embeddings",
        "threshold": NEAR_DUP,
        "test_images_with_near_identical_dev_neighbour": int((~keep).sum()),
        "of_which_fractured": int(y[test][~keep].sum()),
        "nn_cosine_percentiles": {str(q): r4(np.percentile(nn, q)) for q in (5, 25, 50, 75, 95, 99)},
        "auc_without_them": {},
    }
    if keep.sum() and 0 < y[test][keep].sum() < keep.sum():
        for k, p in preds.items():
            sm = summary(y[test][keep], p[keep])
            out["auc_without_them"][k] = {
                "n": sm["n"],
                "positives": sm["positives"],
                "auc": r4(sm["auc"]),
                "auc_ci": [r4(v) for v in sm["auc_ci"]],
            }
    return out


# --------------------------------------------------------------------------------------------- API parity
def time_e2e(rows, test, preds_by_variant: dict, n: int) -> dict:
    """Run the API module (fracture.run) on n TEST images: end-to-end latency and score parity."""
    os.environ["ARTIFACTS_DIR"] = str(ART)
    import torch
    from app.models import fracture
    from PIL import Image, ImageFile

    ImageFile.LOAD_TRUNCATED_IMAGES = True  # same decoding as extract_features.py (a few FracAtlas JPEGs are cut short)
    fracture.best_head.cache_clear()
    fracture.artifact.cache_clear()
    torch.set_num_threads(int(os.getenv("OMP_NUM_THREADS", "6")))
    img = DATA / "raw" / "FracAtlas" / "images"
    with Image.open(img / rows[test[0]]["file"]) as im:
        fracture.run(im.convert("RGB"))  # load models
    totals, head_ms, yolo_ms, diffs, variant, errors = [], [], [], [], None, []
    for j in range(min(n, len(test))):
        with Image.open(img / rows[test[j]]["file"]) as im:
            im = im.convert("RGB")
            t = time.perf_counter()
            r = fracture.run(im)
            totals.append(time.perf_counter() - t)
        mh, my = r["models"].get("fracture_head", {}), r["models"].get("fracture_yolo", {})
        head_ms.append(mh.get("ms", np.nan))
        yolo_ms.append(my.get("ms", np.nan))
        errors += [m["error"] for m in (mh, my) if not m.get("ok")]
        variant = mh.get("variant", variant)
        if r["fracture"]["score"] is not None and variant in preds_by_variant:
            diffs.append(abs(r["fracture"]["score"] - preds_by_variant[variant][j]))
    return {
        "what": "api/app/models/fracture.py run(): best head incl. backbone embedding(s) + YOLO boxes",
        "n": len(totals),
        "variant_used": variant,
        "median_total_s": r4(np.median(totals)),
        "median_head_ms_incl_embedding": r4(np.nanmedian(head_ms)),
        "median_yolo_ms": r4(np.nanmedian(yolo_ms)),
        "max_abs_score_difference_vs_benchmark": r4(max(diffs)) if diffs else None,
        "errors": sorted(set(errors)),
        "hardware": f"GCP VM CPU only, {torch.get_num_threads()} torch threads, shared with other jobs",
    }


# ---------------------------------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", default="raddino,medsiglip,concat")
    ap.add_argument("--summary", type=Path, default=SUMMARY)
    ap.add_argument("--time-e2e", type=int, default=0, help="also time fracture.run() on N test images")
    a = ap.parse_args()
    rows = manifest()
    files = [r["file"] for r in rows]
    y = np.array([int(r["fractured"]) for r in rows])
    part = np.array([r["body_part"] for r in rows])
    strata = np.array([f"{p}-{l}" for p, l in zip(part, y)])
    idx = np.arange(len(rows))
    dev, test = train_test_split(idx, test_size=0.20, stratify=strata, random_state=SEED)
    print(
        f"images {len(rows)} (fractured {y.sum()}) · dev {len(dev)} · test {len(test)} "
        f"(fractured {y[test].sum()})",
        flush=True,
    )
    ART.mkdir(parents=True, exist_ok=True)

    emb, secs = {}, {}
    for b in ("raddino", "medsiglip"):
        got = load_backbone(b, files)
        if got is not None:
            emb[b] = got[0]
            secs[b] = timing(got[1], got[2], f"{b} embedding (api/app/models/{b}.py)")

    engines, preds, heads = {}, {}, {}
    for v in [s.strip() for s in a.variants.split(",") if s.strip()]:
        if not all(b in emb for b in BACKBONES[v]):
            print(f"{v}: features missing, skipped")
            continue
        X = design(v, {b: emb[b] for b in BACKBONES[v]})
        out = train_variant(v, X, rows, y, part, strata, dev, test, {b: secs[b] for b in BACKBONES[v]})
        engines[f"fracture_head_{v}"] = out["engine"]
        preds[f"fracture_head_{v}"] = heads[v] = out["p_test"]
    yolo = eval_yolo(rows, y, part, dev, test)
    if yolo:
        engines["fracture_yolo"] = yolo["engine"]
        preds["fracture_yolo"] = yolo["p_test"]

    # Per-image TEST predictions (private: artifacts dir / bucket, never the repo).
    with (ART / "fracture_test_predictions.csv").open("w", newline="") as f:
        w = csv.writer(f)
        cols = list(preds)
        w.writerow(["file", "body_part", "fractured", *cols])
        for j, i in enumerate(test):
            w.writerow(
                [
                    rows[i]["file"],
                    rows[i]["body_part"],
                    rows[i]["fractured"],
                    *[f"{preds[c][j]:.6f}" for c in cols],
                ]
            )
    (ART / "fracture_split.json").write_text(
        json.dumps(
            {"seed": SEED, "dev": len(dev), "test": len(test), "test_files": [rows[i]["file"] for i in test]}
        )
    )

    best = max(heads, key=lambda v: engines[f"fracture_head_{v}"]["auc"]) if heads else None
    comparison = {}
    if best and yolo:
        comparison = {
            "best_head": f"fracture_head_{best}",
            "vs": "fracture_yolo",
            "n": int(len(test)),
            **paired_auc_diff(y[test], heads[best], yolo["p_test"]),
        }
        for v in heads:
            if v != best:
                comparison[f"{best}_minus_{v}"] = paired_auc_diff(y[test], heads[best], heads[v])
    dup = near_duplicates(emb["raddino"], y, dev, test, preds) if "raddino" in emb else None
    e2e = time_e2e(rows, test, heads, a.time_e2e) if a.time_e2e and best else None

    counts: dict[str, list[int]] = {}
    for r in rows:
        counts.setdefault(r["body_part"], [0, 0])[int(r["fractured"])] += 1
    report = {
        "benchmark": "FracAtlas: image-level fracture detection on musculoskeletal radiographs (+ YOLO localisation)",
        "module": "CarePlix RadAI bone X-ray fracture detection (research prototype, non-commercial testing)",
        "generated": datetime.now(UTC).strftime("%Y-%m-%d"),
        "dataset": {
            "name": "FracAtlas v7",
            "n_images": len(rows),
            "n_fractured": int(y.sum()),
            "by_body_part": {p: {"n": c[0] + c[1], "fractured": c[1]} for p, c in sorted(counts.items())},
            "citation": "Abedeen I. et al. FracAtlas: A Dataset for Fracture Classification, Localization and "
            "Segmentation of Musculoskeletal Radiographs. Sci Data 10, 521 (2023). "
            "doi:10.1038/s41597-023-02432-4",
            "source": "https://doi.org/10.6084/m9.figshare.22363012.v7 (FracAtlas.zip, MD5 "
            "fe9da2c7c285915ebee69dfdab8fd396)",
            "licence": "CC BY 4.0",
            "split": {
                "seed": SEED,
                "test_fraction": 0.2,
                "stratified_by": "fractured x body part",
                "n_dev": len(dev),
                "n_test": len(test),
                "test_fractured": int(y[test].sum()),
            },
        },
        "protocol": (
            "20% held-out TEST (stratified fractured x body part, fixed seed), 5-fold CV on DEV over C, "
            "thresholds at >=90% (standard) and >=95% (high_sensitivity) DEV out-of-fold sensitivity, "
            "refit on DEV, TEST scored once. AUC 95% CI: 2,000 stratified bootstrap resamples; "
            "sensitivity/specificity 95% CI: Wilson. Same TEST images for every engine."
        ),
        "engines": engines,
        "selected_for_api": {
            "engine": f"fracture_head_{best}" if best else None,
            "rule": "highest held-out TEST AUC (as specified; see caveats)",
            "dev_oof_auc_ranking": sorted(heads, key=lambda v: -engines[f"fracture_head_{v}"]["dev_oof_auc"]),
        },
        "comparison_test": comparison,
        "near_duplicate_check": dup,
        "api_end_to_end": e2e,
        "competitor_published": {
            "Qure.ai qMSK": {
                "peer_reviewed_fracture_metrics": "not found",
                "fda_510k": "not found (no Qure.ai musculoskeletal/fracture X-ray 510(k) located; Qure.ai "
                "clearances found are head CT qER and chest X-ray qXR products)",
                "nice": "NICE HTG739 (14 Jan 2025, AI to help detect fractures on X-rays in urgent care): qMSK "
                "may be used only in research in adults; NICE identified no studies of qMSK comparing "
                "reading with and without the technology. No accuracy figures reported for qMSK.",
                "vendor_claim": "qure.ai product page states >0.9 sensitivity for signs of fracture, with no "
                "dataset, reference standard or specificity: not comparable, not used",
                "searched": "2026-12-08: PubMed, web search (FDA 510(k) database pages, NICE, qure.ai)",
            }
        },
        "sources_and_licences": [
            {"item": "FracAtlas v7", "licence": "CC BY 4.0", "use": "training (DEV) and evaluation (TEST)"},
            {
                "item": "RAD-DINO (microsoft/rad-dino)",
                "licence": "MIT; model card: research use only, not for clinical practice",
                "use": "frozen backbone",
            },
            {
                "item": "MedSigLIP (google/medsiglip-448)",
                "licence": "Health AI Developer Foundations terms",
                "use": "frozen backbone",
            },
            {
                "item": "YOLOv8s fracture weights (RuiyangJu/Bone_Fracture_Detection_YOLOv8 release Trained_model)",
                "licence": "repository MIT; trained on GRAZPEDWRI-DX (Nagy E. et al., Sci Data 9, 222 (2022), "
                "CC BY 4.0)",
                "use": "external localiser, evaluated only",
            },
            {
                "item": "ultralytics (YOLO runtime)",
                "licence": "AGPL-3.0",
                "use": "inference only; fine for research testing, needs an Enterprise licence or replacement "
                "before any commercial or closed-source deployment",
            },
        ],
        "caveats": [
            "Internal test only: TEST images come from the same three Bangladeshi hospitals as the training "
            "images. No external test set was available for the heads; expect lower performance elsewhere.",
            "FracAtlas publishes no patient ids: views of one patient can sit in both DEV and TEST (see "
            "near_duplicate_check), which can inflate the head AUCs.",
            "The API head is chosen by TEST AUC (as specified), a mild optimistic bias for the chosen head; the "
            "DEV out-of-fold ranking is reported alongside.",
            "Image-level labels only: the heads say whether a fracture is present, not where; boxes come from YOLO.",
            "YOLO is external for FracAtlas (trained on paediatric wrist radiographs from one Austrian centre); its "
            "max-box confidence is a proxy image score, not what the model was trained to output.",
            "Hip and shoulder have very few fractured TEST images; their per-part metrics are not estimable.",
            "Embeddings use the backbones' standard preprocessing (RAD-DINO centre-crops the shortest side), so "
            "fractures at the edges of elongated images may be cropped out for the RAD-DINO head.",
            "Research prototype for non-commercial testing; not a medical device; not for clinical use.",
        ],
    }
    a.summary.parent.mkdir(parents=True, exist_ok=True)
    a.summary.write_text(json.dumps(report, indent=1, default=float, ensure_ascii=False) + "\n")
    print("wrote", a.summary, "and", ART, flush=True)


if __name__ == "__main__":
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    main()
