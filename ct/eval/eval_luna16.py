"""LUNA16 nodule-detection benchmark for the chest CT module, plus end-to-end sanity runs (runs on the VM, CPU).

    python ct/eval/eval_luna16.py detect   --luna DATA/luna16 --subsets 0 1 --out OUT/luna16_dets.csv
    python ct/eval/eval_luna16.py froc     --luna DATA/luna16 --times OUT/luna16_times.csv [OUT/luna16_times_b.csv] \
                                           --split DATA/LUNA16_datasplit/mhd_original/dataset_fold0.json \
                                           --sanity OUT/sanity.json --lungmask OUT/lungmask.json \
                                           --json ct/eval/benchmarks/luna16.json
    python ct/eval/eval_luna16.py selftest --luna DATA/luna16      # FROC port vs the official example output
    python ct/eval/eval_luna16.py lungmask --luna DATA/luna16 --n 10 --out OUT/lungmask.json
    python ct/eval/eval_luna16.py cropcheck --luna DATA/luna16 --scans UID [UID ...] --out OUT/cropcheck.json
    python ct/eval/eval_luna16.py sanity   --dicom DIR [DIR ...] --out OUT/sanity.json [--sybil-demo DIR]
    python ct/eval/eval_luna16.py cacrange --dicom DIR [DIR ...] --whole 1 --out OUT/cac_range.json

Data: LUNA16 (Zenodo 3723295 / 4121926; CC BY 4.0): subsetN/*.mhd, annotations.csv, evaluationScript.zip (for
annotations_excluded.csv and the example submission), seg-lungs-LUNA16. The MONAI bundle was trained on LUNA16 fold 0
of the nnDetection split (MONAI-extra-test-data LUNA16_datasplit): training = nodule-bearing scans of subsets 1-9,
validation = nodule-bearing scans of subset0. Nodule-free scans are in no split. So subset0 is held out from training
(but its nodule scans were the bundle's validation set), and subset1's nodule scans were seen in training.

FROC follows the official noduleCADEvaluationLUNA16.py (ported to Python 3, same rules): a detection is a hit when
its centre lies within the nodule radius of an annotation; extra hits on a nodule are ignored; hits on
annotations_excluded.csv findings (radius 5 mm when the diameter is -1) are ignored; at most 100 marks per scan;
sensitivity at 1/8 ... 8 FP/scan by linear interpolation; CPM = their mean. The CI is a 1000-resample bootstrap over
scans (percentile 95%), as in the official script. Per-scan predictions are never written to the repo.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import resource
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # ct/ -> `app` package

FP_RATES = [0.125, 0.25, 0.5, 1, 2, 4, 8]
MAX_MARKS = 100


# ------------------------------------------------------------------ data
def load_mhd_series(path: str):
    import SimpleITK as sitk

    from app.series import Series

    img = sitk.ReadImage(path)
    return Series(sitk.GetArrayFromImage(img).astype(np.float32), tuple(img.GetSpacing()[::-1]),
                  tuple(img.GetOrigin()), tuple(img.GetDirection()), [],
                  {"SeriesInstanceUID": Path(path).stem})


def scans(luna: Path, subsets) -> list[tuple[str, int, Path]]:
    out = []
    for s in subsets:
        out += [(p.stem, s, p) for p in sorted((luna / f"subset{s}").glob("*.mhd"))]
    return out


def read_annotations(path: Path) -> dict[str, list[tuple[float, float, float, float]]]:
    d = defaultdict(list)
    with open(path) as fh:
        for r in csv.DictReader(fh):
            d[r["seriesuid"]].append((float(r["coordX"]), float(r["coordY"]), float(r["coordZ"]),
                                      float(r["diameter_mm"])))
    return d


def excluded_path(luna: Path) -> Path:
    return next(luna.rglob("annotations_excluded.csv"))


# ------------------------------------------------------------------ detection
def cmd_detect(a) -> None:
    import torch

    torch.set_num_threads(a.threads)
    from app import chest

    out, times = Path(a.out), Path(a.out).with_name(Path(a.out).stem.replace("dets", "times") + ".csv")
    done = set()
    if times.exists():
        with open(times) as fh:
            done = {r["seriesuid"] for r in csv.DictReader(fh)}
    todo = [s for s in scans(Path(a.luna), a.subsets) if s[0] not in done]
    todo = (todo[::-1] if a.reverse else todo)[: a.limit or None]  # --reverse: a second worker from the other end
    new_d, new_t = not out.exists(), not times.exists()
    with open(out, "a", newline="") as fd, open(times, "a", newline="") as ft:
        wd, wt = csv.writer(fd), csv.writer(ft)
        if new_d:
            wd.writerow(["seriesuid", "subset", "coordX", "coordY", "coordZ", "w_mm", "h_mm", "d_mm", "probability"])
        if new_t:
            wt.writerow(["seriesuid", "subset", "seconds", "n_dets", "z", "y", "x", "dz", "maxrss_gb"])
        for i, (uid, sub, path) in enumerate(todo, 1):
            s = load_mhd_series(str(path))
            t0 = time.monotonic()
            dets = chest.detect_nodules(s)
            secs = time.monotonic() - t0
            for d in dets:
                wd.writerow([uid, sub, *[f"{v:.3f}" for v in d["centre_lps"]], *[f"{v:.3f}" for v in d["size_mm"]],
                             f"{d['score']:.6f}"])
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6
            wt.writerow([uid, sub, f"{secs:.2f}", len(dets), *s.hu.shape, f"{s.spacing[0]:.3f}", f"{rss:.2f}"])
            fd.flush()
            ft.flush()
            print(f"[{i}/{len(todo)}] subset{sub} {uid[-12:]} {secs:.1f}s {len(dets)} dets "
                  f"top={dets[0]['score'] if dets else 0:.3f} rss={rss:.1f}GB", flush=True)


# ------------------------------------------------------------------ FROC (port of noduleCADEvaluationLUNA16.py)
def per_scan_froc_entries(uids, dets, ann, excl, max_marks=MAX_MARKS):
    """Per scan: (gt, prob, excluded) arrays exactly as the official script builds FROCGTList/ProbList/excludeList,
    plus per-nodule match info for size analyses."""
    entries, nodules = {}, []
    for uid in uids:
        c = sorted(dets.get(uid, []), key=lambda r: -r[-1])[:max_marks]
        pts = np.array([r[:3] for r in c], float).reshape(-1, 3)
        prob = np.array([r[-1] for r in c], float)
        size = np.array([r[3:6] for r in c], float).reshape(-1, 3)
        fp = np.ones(len(c), bool)
        gt, pr, ex = [], [], []
        for x, y, z, dia in ann.get(uid, []):
            r2 = (dia / 2.0) ** 2
            hit = ((pts - (x, y, z)) ** 2).sum(1) < r2
            fp &= ~hit
            if hit.any():
                j = np.where(hit)[0][np.argmax(prob[hit])]
                gt.append(1.0), pr.append(prob[j]), ex.append(False)
                nodules.append({"uid": uid, "diameter": dia, "score": float(prob[j]), "est": size[j].tolist()})
            else:
                gt.append(1.0), pr.append(-1e9), ex.append(True)
                nodules.append({"uid": uid, "diameter": dia, "score": None, "est": None})
        for x, y, z, dia in excl.get(uid, []):
            dia = 10.0 if dia < 0 else dia
            fp &= ~(((pts - (x, y, z)) ** 2).sum(1) < (dia / 2.0) ** 2)
        gt += [0.0] * int(fp.sum())
        pr += prob[fp].tolist()
        ex += [False] * int(fp.sum())
        entries[uid] = (np.array(gt), np.array(pr), np.array(ex, bool))
    return entries, nodules


def compute_froc(gt, prob, excl, n_images):
    from sklearn.metrics import roc_curve

    keep = ~excl
    g, p = gt[keep], prob[keep]
    n_det, n_les = g.sum(), gt.sum()
    if n_les == 0 or len(g) == 0:
        return np.array([0.0]), np.array([0.0]), np.array([np.inf])
    if g.sum() == len(g):  # no false positives at all
        fpr, tpr, thr = roc_curve(np.r_[g, 0], np.r_[p, -1e9])
        fps = np.zeros(len(fpr))
    else:
        fpr, tpr, thr = roc_curve(g, p)
        fps = fpr * (len(p) - n_det) / n_images
    sens = tpr * n_det / n_les
    return fps, sens, thr


def froc_summary(entries: dict, n_boot=1000, seed=0) -> dict:
    uids = list(entries)
    cat = lambda ids: [np.concatenate([entries[u][k] for u in ids]) for k in range(3)]  # noqa: E731
    gt, pr, ex = cat(uids)
    fps, sens, thr = compute_froc(gt, pr, ex, len(uids))
    point = np.interp(FP_RATES, fps, sens)
    rng = np.random.default_rng(seed)
    boots = []
    for _ in range(n_boot):
        ids = [uids[i] for i in rng.integers(0, len(uids), len(uids))]
        f, s, _ = compute_froc(*cat(ids), len(ids))
        boots.append(np.interp(FP_RATES, f, s))
    boots = np.array(boots)
    cpm_b = boots.mean(1)
    lo, hi = np.percentile(boots, [2.5, 97.5], axis=0)
    # score thresholds for the module's operating points: the lowest threshold with <= r FP per scan, read off the
    # sorted FP scores (roc_curve drops collinear points, so its thresholds are too coarse for this)
    fp_scores = np.sort(pr[(gt == 0) & ~ex])[::-1]
    thr_at = {}
    for r in (1, 4):
        k = int(r * len(uids))
        t = float(fp_scores[k]) + 1e-4 if k < len(fp_scores) else 0.0
        hit = (gt == 1) & ~ex & (pr >= t)
        thr_at[f"{r}_fp_per_scan"] = {"threshold": round(t, 4), "sensitivity": round(float(hit.sum() / gt.sum()), 4),
                                      "fp_per_scan": round(float((fp_scores >= t).sum() / len(uids)), 3)}
    return {
        "n_scans": len(uids), "n_nodules": int(gt.sum()),
        "detected_any_score": int((~ex & (gt == 1)).sum()),
        "fp_rates": FP_RATES,
        "sensitivity": [round(float(v), 4) for v in point],
        "sensitivity_ci95": [[round(float(a_), 4), round(float(b_), 4)] for a_, b_ in zip(lo, hi)],
        "cpm": round(float(point.mean()), 4),
        "cpm_ci95": [round(float(np.percentile(cpm_b, 2.5)), 4), round(float(np.percentile(cpm_b, 97.5)), 4)],
        "score_threshold_at": thr_at,
    }


def size_analysis(nodules, threshold):
    bands = [(0, 6, "<6 mm"), (6, 8, "6-<8 mm"), (8, 15, "8-<15 mm"), (15, 1e9, ">=15 mm")]
    out = {}
    for lo, hi, name in bands:
        ns = [n for n in nodules if lo <= n["diameter"] < hi]
        hit = [n for n in ns if n["score"] is not None and n["score"] >= threshold]
        out[name] = {"nodules": len(ns), "sensitivity_at_threshold": round(len(hit) / len(ns), 4) if ns else None}
    tp = [n for n in nodules if n["est"] is not None]
    est = np.array([np.mean(n["est"]) for n in tp])
    ref = np.array([n["diameter"] for n in tp])
    err = est - ref
    agree = np.mean([_band(e) == _band(r) for e, r in zip(est, ref)]) if len(tp) else None
    return out, {"n_matched": len(tp), "mean_bias_mm": round(float(err.mean()), 2),
                 "mae_mm": round(float(np.abs(err).mean()), 2),
                 "loa_mm": [round(float(err.mean() - 1.96 * err.std(ddof=1)), 2),
                            round(float(err.mean() + 1.96 * err.std(ddof=1)), 2)],
                 "pearson_r": round(float(np.corrcoef(est, ref)[0, 1]), 3),
                 "size_category_agreement": round(float(agree), 3)}


def scan_level(uids, dets, ann, threshold, n_boot=1000, seed=0) -> dict:
    """'Lung nodule present' = max detection score per scan vs >= 1 LUNA16 nodule (>= 3 mm, >= 3/4 readers)."""
    from sklearn.metrics import roc_auc_score

    y = np.array([len(ann.get(u, [])) > 0 for u in uids], int)
    sc = np.array([max((r[-1] for r in dets.get(u, [])), default=0.0) for u in uids])
    if y.min() == y.max():
        return {"n_scans": len(uids), "note": "one class only"}
    rng, boots = np.random.default_rng(seed), []
    for _ in range(n_boot):
        i = rng.integers(0, len(uids), len(uids))
        if y[i].min() != y[i].max():
            boots.append(roc_auc_score(y[i], sc[i]))
    flag = sc >= threshold
    return {"n_scans": len(uids), "with_nodules": int(y.sum()), "without": int((1 - y).sum()),
            "auroc": round(float(roc_auc_score(y, sc)), 4),
            "auroc_ci95": [round(float(np.percentile(boots, 2.5)), 4), round(float(np.percentile(boots, 97.5)), 4)],
            "at_threshold": threshold, "sensitivity": round(float(flag[y == 1].mean()), 4),
            "specificity": round(float((~flag[y == 0]).mean()), 4),
            "note": "LUNA16 'without' scans can still hold excluded findings (< 3 mm or < 3 readers)"}


def _band(d):
    return 0 if d < 6 else 1 if d < 8 else 2 if d < 15 else 3


def read_dets(path) -> tuple[dict, dict]:
    dets, subset = defaultdict(list), {}
    with open(path) as fh:
        for r in csv.DictReader(fh):
            dets[r["seriesuid"]].append([float(r[k]) for k in ("coordX", "coordY", "coordZ", "w_mm", "h_mm", "d_mm",
                                                               "probability")])
            subset[r["seriesuid"]] = int(r["subset"])
    return dets, subset


def cmd_froc(a) -> None:
    luna = Path(a.luna)
    dets, times, seen_t = defaultdict(list), [], set()
    for w, f in enumerate(a.times):  # several workers: first occurrence of a scan wins, detections from that worker
        with open(f) as fh:
            rows = [{**r, "worker": w} for r in csv.DictReader(fh) if r["seriesuid"] not in seen_t]
        d_f, _ = read_dets(str(f).replace("times", "dets"))
        for r in rows:
            seen_t.add(r["seriesuid"])
            dets[r["seriesuid"]] = d_f.get(r["seriesuid"], [])
        times += rows
    ann, excl = read_annotations(luna / "annotations.csv"), read_annotations(excluded_path(luna))
    split = json.load(open(a.split))
    seen = {Path(x["image"]).stem for x in split["training"]}
    val = {Path(x["image"]).stem for x in split["validation"]}
    by_subset = defaultdict(list)
    for t in times:
        by_subset[int(t["subset"])].append(t["seriesuid"])
    groups = {}
    for s, uids in sorted(by_subset.items()):
        n_seen = sum(u in seen for u in uids)
        groups[f"subset{s}"] = (uids, f"{n_seen}/{len(uids)} scans in the bundle's training set, "
                                      f"{sum(u in val for u in uids)} in its validation set")
    all_uids = [u for uids in by_subset.values() for u in uids]
    groups["all"] = (all_uids, "pooled; includes training-set scans, optimistic")
    res = {}
    for name, (uids, note) in groups.items():
        entries, nodules = per_scan_froc_entries(uids, dets, ann, excl)
        r = froc_summary(entries, a.boot)
        r["note"] = note
        res[name] = (r, nodules)
        print(name, r["n_scans"], "scans", r["n_nodules"], "nodules, CPM", r["cpm"], r["cpm_ci95"],
              "sens", r["sensitivity"], "thr", r["score_threshold_at"])
    held = "subset0"
    thr1 = res[held][0]["score_threshold_at"]["1_fp_per_scan"]["threshold"]
    sizes, diam = size_analysis(res[held][1], thr1)
    scan = {name: scan_level(uids, dets, ann, thr1, a.boot) for name, (uids, _) in groups.items()}
    secs = np.array([float(t["seconds"]) for t in times if t["worker"] == 0])  # timing: first worker only
    rss = max(float(t["maxrss_gb"]) for t in times)
    summary = {
        "benchmark": "LUNA16 nodule detection (FROC, official LUNA16 rules)",
        "module": "ct/app/chest.py (chest_ct) - detect_nodules()",
        "generated": time.strftime("%Y-%m-%d"),
        "model": {"id": "monai/lung_nodule_ct_detection", "version": "0.6.8",
                  "source": "MONAI model zoo (https://github.com/Project-MONAI/model-zoo/tree/dev/models/"
                            "lung_nodule_ct_detection)", "licence": "Apache-2.0 (code + weights)",
                  "training_data": "LUNA16 fold 0 of the nnDetection 10-fold split: nodule-bearing scans of subsets "
                                   "1-9 for training, of subset0 for validation/checkpoint selection"},
        "run_notes": a.note or [],
        "dataset": {"name": "LUNA16", "source": "Zenodo 10.5281/zenodo.3723295", "licence": "CC BY 4.0 "
                    "(LIDC-IDRI CC BY 3.0)", "subsets": sorted(by_subset), "reference": "annotations.csv "
                    "(nodules >= 3 mm accepted by >= 3 of 4 radiologists); annotations_excluded.csv ignored"},
        "gate": {  # held-out LUNA16 split, for the registry gate
            "split": held, "n_scans": res[held][0]["n_scans"], "n_nodules": res[held][0]["n_nodules"],
            "external_cpm": res[held][0]["cpm"], "external_cpm_ci95": res[held][0]["cpm_ci95"],
            "external_sensitivity_at_1fp": res[held][0]["sensitivity"][FP_RATES.index(1)],
            "external_sensitivity_at_1fp_ci95": res[held][0]["sensitivity_ci95"][FP_RATES.index(1)],
            "sensitivity_at_2fp": res[held][0]["sensitivity"][FP_RATES.index(2)],
            "sensitivity_at_4fp": res[held][0]["sensitivity"][FP_RATES.index(4)],
            "operating_threshold_1fp": thr1,
            "what_external_means": "held out from the bundle's training (LUNA16 subset0), not a different "
                                   "site: same LIDC-IDRI source, and its nodule scans were the bundle's validation "
                                   "set for checkpoint selection"},
        "results": {k: v[0] for k, v in res.items()},
        "headline": {"split": held, "why": "held out from the bundle's training (nodule scans were its validation "
                     "set, so slightly optimistic for checkpoint selection)",
                     "cpm": res[held][0]["cpm"], "cpm_ci95": res[held][0]["cpm_ci95"]},
        "operating_point": {"chosen_on": held, "score_threshold_1fp": thr1,
                            "score_threshold_4fp": res[held][0]["score_threshold_at"]["4_fp_per_scan"]["threshold"],
                            "sensitivity_by_lung_rads_size_band_at_1fp": sizes,
                            "diameter_estimate_vs_luna16": diam},
        "scan_level_nodule_present": scan,
        "timing_cpu": {"threads": a.threads_note, "seconds_per_scan_mean": round(float(secs.mean()), 1),
                       "seconds_per_scan_median": round(float(np.median(secs)), 1),
                       "seconds_per_scan_p90": round(float(np.percentile(secs, 90)), 1),
                       "peak_rss_gb": round(rss, 1), "n_scans": len(secs),
                       "note": "nodule detector only; VM shared with other jobs, so times are upper-bound-ish"},
    }
    # only aggregates go in the repo; the per-scan files these come from live in GCS (artifacts/benchmarks/)
    if a.lungmask and Path(a.lungmask).exists():
        summary["lung_mask_vs_luna16_masks"] = json.load(open(a.lungmask))
    if a.cropcheck and Path(a.cropcheck).exists():
        summary["crop_vs_full_volume"] = summarise_cropcheck(json.load(open(a.cropcheck)))
    if a.sanity and Path(a.sanity).exists():
        sv = json.load(open(a.sanity))
        summary["end_to_end_sanity"] = summarise_sanity(sv)
        if a.cacrange and Path(a.cacrange).exists():
            summary["ai_cac_heart_range_check"] = summarise_cacrange(json.load(open(a.cacrange)),
                                                                     [r["cac_agatston"] for r in sv["runs"]])
            summary["end_to_end_sanity"]["note_cac"] = "AI-CAC here scored every slab (before the heart-range change)"
    summary["qure_published"] = QURE
    summary["caveats"] = CAVEATS
    Path(a.json).parent.mkdir(parents=True, exist_ok=True)
    Path(a.json).write_text(json.dumps(summary, indent=2) + "\n")
    print("wrote", a.json)


def summarise_cropcheck(c: dict) -> dict:
    rows = c["scans"]
    out = {"what": c["what"], "n_scans": len(rows),
           "note": "small sample (CPU budget); on these scans the full volume also fit in one network pass, so the "
                   "crop vs the bundle's multi-window sliding inference on large scans is not measured here",
           "detections_score_ge_0.1_matched": f"{sum(r['matched_within_3mm'] for r in rows)}/"
                                              f"{sum(r['n_full'] for r in rows)} (full) vs "
                                              f"{sum(r['n_crop'] for r in rows)} (crop)",
           "max_abs_score_diff": max((r["max_abs_score_diff"] or 0) for r in rows),
           "n_luna16_nodules": sum(len(r["nodule_scores_full"]) for r in rows),
           "luna16_nodules_max_abs_score_diff": round(max((abs(f - c_) for r in rows for f, c_ in
                                                          zip(r["nodule_scores_full"], r["nodule_scores_crop"])),
                                                         default=0.0), 4),
           "seconds": [r["seconds"] for r in rows]}
    if any("itk_vs_full" in r for r in rows):
        out["bundle_itk_loader_vs_module_full"] = [r["itk_vs_full"] for r in rows if "itk_vs_full" in r]
    return out


def summarise_sanity(sv: dict) -> dict:
    runs = sv["runs"]
    secs = defaultdict(list)
    for r in runs:
        for k, v in r["models"].items():
            secs[k].append(v["seconds"])
    states = {k: sorted({r["models"][k]["state"] for r in runs if k in r["models"]}) for k in secs}
    risk6 = [r["sybil_risk_pct"][-1] for r in runs if r["sybil_risk_pct"]]
    out = {"n_series": len(runs),
           "series": [f"{r['description'][:40] or 'n/a'} | {r['shape'][0]} slices x {r['spacing_mm'][0]} mm | "
                      f"kernel {r['kernel']}" for r in runs],
           "model_states": states,
           "seconds_per_series_mean": {k: round(float(np.mean(v)), 1) for k, v in secs.items()},
           "seconds_total_mean": round(float(np.mean([r["seconds_total"] for r in runs])), 1),
           "peak_rss_gb": max(r["maxrss_gb"] for r in runs),
           "checks_passed": {k: sum(bool(r["checks"][k]) for r in runs) for k in runs[0]["checks"]},
           "sybil_6y_risk_pct_range": [min(risk6), max(risk6)] if risk6 else None,
           "cac_categories": sorted(str(r["cac_category"]) for r in runs),
           "laa950_pct_range": [min(r["laa950_pct"] for r in runs if r["laa950_pct"] is not None),
                                max(r["laa950_pct"] for r in runs if r["laa950_pct"] is not None)],
           "lung_volume_ml_range": [min(r["lung_ml"] for r in runs if r["lung_ml"]),
                                    max(r["lung_ml"] for r in runs if r["lung_ml"])]}
    if "sybil_regression" in sv:
        reg = sv["sybil_regression"]
        out["sybil_dependency_regression"] = {
            "what": "Sybil authors' demo scan + expected scores (tests/regression_test.py) under this requirements set",
            "years_matching_rel_1e-6": f"{reg['n_match_rel_1e-6']}/6", "max_abs_diff": reg["max_abs_diff"],
            "years_differing": [i + 1 for i, (x, y) in enumerate(zip(reg["expected"], reg["got"]))
                                if not math.isclose(x, y, rel_tol=1e-5)],
            "calibrated_change_for_raw_pm_1e-3": reg["calibrated_change_for_raw_pm_1e-3"],
            "interpretation": "years 1 and 3-6 match to 1e-6; year 2 differs. Our raw year-2 score sits on a flat "
                              "segment of the year-2 isotonic calibrator (raw +-1e-3 changes no calibrated value), "
                              "and torch-version numeric drift is ~1e-6, so the gap most likely comes from the "
                              "calibrator file (release v1.5.0) differing from the one the test values were made "
                              "with, not from the dependency upgrade. Not proven."}
    out["timing_note"] = "3 torch threads on a 16-vCPU VM at load ~45 (other jobs); expect several times faster alone"
    return out


QURE = {
    "qCT Lung v1.0": {
        "source": "FDA 510(k) K261517 summary (cleared 2026-09-14), "
                  "https://www.accessdata.fda.gov/cdrh_docs/pdf26/K261517.pdf",
        "standalone": "670 LDCT screening scans (462 with >= 1 nodule, 208 without), reference by 3 ABR thoracic "
                      "radiologists: scan-level AUROC 0.912 (95% CI 0.892-0.933); average-diameter bias -0.36 mm "
                      "(LoA -3.48 to 2.77 mm); calcification AUROC 0.959, spiculation 0.851, texture macro 0.934",
        "mrmc": "300 cases, 16 readers: detection wAFROC 0.655 unaided -> 0.763 aided",
        "comparable_to_luna16_cpm": False,
        "note": "No lesion-level FROC / sensitivity-at-FP-per-scan or LUNA16 result is published; Qure's marketing "
                "claim (~95% sensitivity, <1 FP/scan) is not in the 510(k) summary and is not peer reviewed.",
    },
    "qCT CAC": {"source": "FDA 510(k) K262558 (announced 2026-11-30)",
                "note": "510(k) summary PDF not available at the time of writing; no performance numbers found."},
}

CAVEATS = [
    "Headline numbers are subset0, the only LUNA16 subset held out from the bundle's training; its nodule scans "
    "were the bundle's validation set (checkpoint selection), so even these are mildly optimistic.",
    "subset1 nodule scans were in the bundle's training set: subset1 and pooled numbers are optimistic (seen data).",
    "LUNA16 is LIDC-IDRI (mixed diagnostic and screening CT, 2000s scanners, mostly <= 2.5 mm slices); "
    "performance on other populations, low-dose protocols or thick slices is not measured here.",
    "CPU timing on a shared 16-vCPU VM with torch limited to 6 threads.",
    "The size band is a Lung-RADS-style diameter band only, not a Lung-RADS category.",
    "Research prototype; not a medical device.",
]


# ------------------------------------------------------------------ self-test of the FROC port
def cmd_selftest(a) -> None:
    """Run the port on the official example submission and compare with the shipped CADAnalysis/FROC outputs."""
    luna = Path(a.luna)
    root = next(luna.rglob("noduleCADEvaluationLUNA16.py")).parent
    ann = read_annotations(root / "annotations" / "annotations.csv")
    excl = read_annotations(root / "annotations" / "annotations_excluded.csv")
    uids = [r[0] for r in csv.reader(open(root / "annotations" / "seriesuids.csv"))]
    dets = defaultdict(list)
    with open(root / "exampleFiles" / "submission" / "sampleSubmission.csv") as fh:
        for r in csv.DictReader(fh):
            dets[r["seriesuid"]].append([float(r["coordX"]), float(r["coordY"]), float(r["coordZ"]), 0, 0, 0,
                                         float(r["probability"])])
    entries, nodules = per_scan_froc_entries(uids, dets, ann, excl, a.max_marks or None)
    gt, pr, ex = [np.concatenate([e[k] for e in entries.values()]) for k in range(3)]
    fps, sens, _ = compute_froc(gt, pr, ex, len(uids))
    print("port: TP", int(((gt == 1) & ~ex).sum()), "FN", int(ex.sum()), "FP", int((gt == 0).sum()),
          "CPM", round(float(np.interp(FP_RATES, fps, sens).mean()), 4))
    print(open(root / "exampleFiles" / "evaluation" / "CADAnalysis.txt").read())
    ref = np.loadtxt(root / "exampleFiles" / "evaluation" / "froc_sampleSubmission.txt", delimiter=",")
    print("official CPM from shipped FROC curve", round(float(np.interp(FP_RATES, ref[:, 0], ref[:, 1]).mean()), 4))


# ------------------------------------------------------------------ crop vs full-volume equivalence
def compare_dets(a_, b_, min_score=0.1, tol_mm=3.0) -> dict:
    """Match detections (score >= min_score in either run) by centre distance; report score differences."""
    a_ = [d for d in a_ if d["score"] >= min_score]
    b_ = [d for d in b_ if d["score"] >= min_score]
    pa = np.array([d["centre_lps"] for d in a_]).reshape(-1, 3)
    pb = np.array([d["centre_lps"] for d in b_]).reshape(-1, 3)
    matched, diffs = 0, []
    for i, d in enumerate(a_):
        if len(pb):
            j = int(np.argmin(((pb - pa[i]) ** 2).sum(1)))
            if np.sqrt(((pb[j] - pa[i]) ** 2).sum()) <= tol_mm:
                matched += 1
                diffs.append(abs(d["score"] - b_[j]["score"]))
    return {"n_full": len(a_), "n_crop": len(b_), "matched_within_3mm": matched,
            "max_abs_score_diff": round(float(max(diffs)), 4) if diffs else None,
            "mean_abs_score_diff": round(float(np.mean(diffs)), 4) if diffs else None}


def cmd_cropcheck(a) -> None:
    import torch

    torch.set_num_threads(a.threads)
    from app import chest

    luna, rows = Path(a.luna), []
    ann = read_annotations(luna / "annotations.csv")
    for uid in a.scans:
        path = next(luna.glob(f"subset*/{uid}.mhd"))
        s = load_mhd_series(str(path))
        cache = Path(a.cache_dir) / f"t_detect_{uid[-6:]}.json" if a.cache_dir else None
        res = json.load(open(cache)) if cache and cache.exists() else {}
        secs = {}
        for mode in ("full", "crop"):
            if mode not in res:
                os.environ["CHEST_NODULE_CROP"] = "on" if mode == "crop" else "off"
                t0 = time.monotonic()
                res[mode] = chest.detect_nodules(s)
                secs[mode] = round(time.monotonic() - t0, 1)
        row = {"uid": uid, "shape": list(s.hu.shape), "seconds": secs, **compare_dets(res["full"], res["crop"])}
        if "itk" in res:  # the bundle's own LoadImaged(itkreader) path vs our in-memory MetaTensor, both full volume
            row["itk_vs_full"] = compare_dets(res["itk"], res["full"], min_score=0.02)
        for mode in ("full", "crop"):  # best score on each LUNA16 nodule
            pts = np.array([d["centre_lps"] for d in res[mode]]).reshape(-1, 3)
            row[f"nodule_scores_{mode}"] = [
                round(max([d["score"] for d, p in zip(res[mode], pts) if ((p - (x, y, z)) ** 2).sum() < (dia / 2) ** 2],
                          default=0.0), 4) for x, y, z, dia in ann.get(uid, [])]
        rows.append(row)
        print(json.dumps(row), flush=True)
    os.environ["CHEST_NODULE_CROP"] = "on"
    Path(a.out).write_text(json.dumps({"what": "lung-bbox crop (+20 mm) vs the bundle's full-volume sliding window",
                                       "scans": rows}, indent=2))


# ------------------------------------------------------------------ lung mask check vs LUNA16 lung masks
def cmd_lungmask(a) -> None:
    import SimpleITK as sitk
    import torch

    torch.set_num_threads(a.threads)
    os.environ.setdefault("CHEST_TORCH_THREADS", str(a.threads))
    from app import chest

    luna = Path(a.luna)
    rows = []
    for uid, sub, path in scans(luna, [0])[: a.n]:
        s = load_mhd_series(str(path))
        ref = sitk.GetArrayFromImage(sitk.ReadImage(str(luna / "seg-lungs-LUNA16" / f"{uid}.mhd")))
        ref_lung = np.isin(ref, (3, 4))
        row = {"uid": uid[-12:], "laa_ref": 100 * float((s.hu[ref_lung] < -950).mean())}
        for name, fn in (("totalseg", chest.lung_mask_totalseg), ("threshold", chest.lung_mask_threshold)):
            t0 = time.monotonic()
            m = fn(s) > 0
            row[f"{name}_s"] = round(time.monotonic() - t0, 1)
            row[f"{name}_dice"] = round(2 * float((m & ref_lung).sum()) / float(m.sum() + ref_lung.sum()), 4)
            row[f"{name}_laa"] = 100 * float((s.hu[m] < -950).mean())
        rows.append(row)
        print(row, flush=True)
    summ = {"reference": "LUNA16 seg-lungs masks (labels 3+4 = lungs; trachea label 5 excluded)", "n_scans": len(rows),
            "source_scans": "first N scans of subset0"}
    for name in ("totalseg", "threshold"):
        d = np.array([r[f"{name}_dice"] for r in rows])
        e = np.array([r[f"{name}_laa"] - r["laa_ref"] for r in rows])
        summ[name] = {"dice_mean": round(float(d.mean()), 4), "dice_min": round(float(d.min()), 4),
                      "laa950_abs_diff_pct_points_mean": round(float(np.abs(e).mean()), 3),
                      "laa950_abs_diff_pct_points_max": round(float(np.abs(e).max()), 3),
                      "seconds_mean": round(float(np.mean([r[f"{name}_s"] for r in rows])), 1)}
    laa = [r["laa_ref"] for r in rows]
    summ["laa950_ref_range_pct"] = [round(min(laa), 2), round(max(laa), 2)]
    Path(a.out).write_text(json.dumps(summ, indent=2))
    print(json.dumps(summ, indent=2))


# ------------------------------------------------------------------ end-to-end sanity (Sybil, AI-CAC, whole module)
def cmd_sanity(a) -> None:
    import torch

    torch.set_num_threads(a.threads)
    os.environ.setdefault("CHEST_TORCH_THREADS", str(a.threads))
    from app import chest
    from app.series import load_dir

    out = {"runs": []}
    for d in a.dicom:
        s = load_dir(d)
        t0 = time.monotonic()
        r = chest.analyze(s)
        secs = time.monotonic() - t0
        Path(a.out).with_name(f"{Path(a.out).stem}_{Path(d).name[-12:]}.json").write_text(json.dumps(r, indent=1))
        m = r["measurements"]
        run = {"series": Path(d).name[-20:], "description": s.meta.get("SeriesDescription", ""),
               "shape": list(s.hu.shape), "spacing_mm": [round(v, 3) for v in s.spacing],
               "kernel": s.meta.get("ConvolutionKernel", ""), "seconds_total": round(secs, 1),
               "models": {k: {"state": v["state"], "seconds": v["seconds"], "detail": v.get("detail", "")[:160]}
                          for k, v in r["models"].items()},
               "sybil_risk_pct": [m[k]["value"] for k in m if k.startswith("Lung cancer risk")],
               "cac_agatston": m.get("Coronary artery calcium (Agatston-equivalent)", {}).get("value"),
               "cac_category": m.get("Coronary artery calcium (Agatston-equivalent)", {}).get("category"),
               "laa950_pct": m.get("Emphysema (LAA-950)", {}).get("value"),
               "lung_ml": m.get("Lung volume", {}).get("value"),
               "nodule_present_score": next((f["score"] for f in r["findings"] if f["name"] == "Lung nodule present"),
                                            None),
               "nodules_listed": [(f["diameter_mm"], f["score"], f.get("location")) for f in r["findings"]
                                  if "diameter_mm" in f][:5],
               "maxrss_gb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 1)}
        risk = run["sybil_risk_pct"]
        run["checks"] = {
            "sybil_monotone_1_to_6y": bool(risk) and all(x <= y + 1e-9 for x, y in zip(risk, risk[1:])),
            "sybil_in_0_100": bool(risk) and all(0 <= x <= 100 for x in risk),
            "cac_nonnegative_int": run["cac_agatston"] is not None and run["cac_agatston"] >= 0,
            "lung_volume_plausible_2_to_9_l": run["lung_ml"] is not None and 2000 <= run["lung_ml"] <= 9000,
        }
        out["runs"].append(run)
        print(json.dumps(run), flush=True)
        Path(a.out).write_text(json.dumps(out, indent=2))  # keep partial results
    if a.sybil_demo:  # authors' demo scan + expected scores (tests/regression_test.py) under our dependency set
        from sybil import Serie

        files = sorted(str(p) for p in Path(a.sybil_demo).rglob("*.dcm"))
        sy = chest._cached("sybil", chest._Sybil).model
        serie = Serie(files)
        raw = np.mean([sy._predict(m, [serie]).scores for m in sy.ensemble], axis=0)  # = Sybil.predict, uncalibrated
        got = sy._calibrate(raw)[0].tolist()
        # how far each year's raw score sits from an isotonic-calibration step: shift raw by +-1e-3 and recalibrate
        step = [round(float(sy._calibrate(raw + 1e-3)[0][i] - sy._calibrate(raw - 1e-3)[0][i]), 6) for i in range(6)]
        exp = [0.021628819563619374, 0.03857256315036462, 0.07191945816622261, 0.07926975188037134,
               0.09584583525781108, 0.13568094038444453]
        out["sybil_regression"] = {"expected": exp, "got": [round(v, 6) for v in got],
                                   "n_match_rel_1e-6": sum(math.isclose(x, y, rel_tol=1e-6) for x, y in zip(exp, got)),
                                   "max_abs_diff": round(max(abs(x - y) for x, y in zip(exp, got)), 6),
                                   "raw_uncalibrated": [round(float(v), 6) for v in raw[0]],
                                   "calibrated_change_for_raw_pm_1e-3": step}
        print(out["sybil_regression"])
    Path(a.out).write_text(json.dumps(out, indent=2))


# ------------------------------------------------------------------ AI-CAC: heart slice range vs whole series
def cmd_cacrange(a) -> None:
    """Score AI-CAC on the TotalSegmentator heart range and (for --whole series) on every slab; time both."""
    import torch

    torch.set_num_threads(a.threads)
    os.environ.setdefault("CHEST_TORCH_THREADS", str(a.threads))
    from app import chest
    from app.series import load_dir

    rows = []
    for i, d in enumerate(a.dicom):
        s = load_dir(d)
        t0 = time.monotonic()
        lobes, heart = chest.lungs_and_heart_totalseg(s)
        row = {"totalseg_s": round(time.monotonic() - t0, 1)}
        rng, row["why"] = chest.cac_range(s, heart, lobes)
        for mode, z in (("heart", rng), ("all", None)):
            if mode == "all" and i >= a.whole:
                continue
            t0 = time.monotonic()
            c = chest.cac_score(s, z)
            row[mode] = {"agatston": c["agatston"], "lesions": c["lesions"], "n_slabs": c["n_slabs"],
                         "n_slabs_series": c["n_slabs_series"], "s": round(time.monotonic() - t0, 1)}
        rows.append(row)
        print(json.dumps(row), flush=True)
    Path(a.out).write_text(json.dumps(rows, indent=1))


def summarise_cacrange(rows: list, whole_from_sanity: list | None = None) -> dict:
    whole = [r["all"]["agatston"] if "all" in r else (whole_from_sanity[i] if whole_from_sanity else None)
             for i, r in enumerate(rows)]
    timed = [r for r in rows if "all" in r]
    return {"what": "AI-CAC on the TotalSegmentator heart slice range (-10/+15 mm) vs every slab of the series",
            "n_series": len(rows),
            "agatston_identical": f"{sum(r['heart']['agatston'] == w for r, w in zip(rows, whole))}/{len(rows)}",
            "slab_fraction_scored": [round(min(r["heart"]["n_slabs"] / r["heart"]["n_slabs_series"] for r in rows), 2),
                                     round(max(r["heart"]["n_slabs"] / r["heart"]["n_slabs_series"] for r in rows), 2)],
            "seconds_whole_vs_heart": [[r["all"]["s"], r["heart"]["s"]] for r in timed],
            "totalseg_lobes_plus_heart_seconds_mean": round(float(np.mean([r["totalseg_s"] for r in rows])), 1),
            "note": "whole-series Agatston for series without a timed whole run comes from the end-to-end sanity run; "
                    "6 torch threads, VM load ~5-9"}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("detect")
    p.add_argument("--luna", required=True)
    p.add_argument("--subsets", type=int, nargs="+", default=[0, 1])
    p.add_argument("--out", required=True)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--reverse", action="store_true")
    p.add_argument("--threads", type=int, default=6)
    p = sp.add_parser("froc")
    p.add_argument("--luna", required=True)
    p.add_argument("--times", nargs="+", required=True, help="times CSV(s); detections are read from the matching "
                                                              "*dets* file")
    p.add_argument("--split", required=True)
    p.add_argument("--json", required=True)
    p.add_argument("--sanity")
    p.add_argument("--lungmask")
    p.add_argument("--cropcheck")
    p.add_argument("--cacrange", help="cacrange JSON (series in the same order as --sanity's)")
    p.add_argument("--boot", type=int, default=1000)
    p.add_argument("--threads-note", default="torch 6 threads, 16-vCPU VM shared with other jobs")
    p.add_argument("--note", action="append", help="free-text run note for the summary (repeatable)")
    p = sp.add_parser("selftest")
    p.add_argument("--luna", required=True)
    p.add_argument("--max-marks", type=int, default=0, help="0 = no cap (the shipped example output used none)")
    p = sp.add_parser("lungmask")
    p.add_argument("--luna", required=True)
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--out", required=True)
    p.add_argument("--threads", type=int, default=6)
    p = sp.add_parser("cropcheck")
    p.add_argument("--luna", required=True)
    p.add_argument("--scans", nargs="+", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--cache-dir", help="reuse t_detect_<uid[-6:]>.json results with 'full'/'crop' keys if present")
    p.add_argument("--threads", type=int, default=6)
    p = sp.add_parser("cacrange")
    p.add_argument("--dicom", nargs="+", required=True)
    p.add_argument("--whole", type=int, default=1, help="also score every slab for the first N series (timed)")
    p.add_argument("--out", required=True)
    p.add_argument("--threads", type=int, default=6)
    p = sp.add_parser("sanity")
    p.add_argument("--dicom", nargs="+", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--sybil-demo")
    p.add_argument("--threads", type=int, default=6)
    a = ap.parse_args()
    {"detect": cmd_detect, "froc": cmd_froc, "selftest": cmd_selftest, "lungmask": cmd_lungmask,
     "cropcheck": cmd_cropcheck, "sanity": cmd_sanity, "cacrange": cmd_cacrange}[a.cmd](a)


if __name__ == "__main__":
    main()
