"""CQ500 head-to-head: CarePlix head CT module vs Qure.ai qER (Chilamkurthy et al., Lancet 2018).

CQ500 (Qure.ai / CARING, CC BY-NC-SA 4.0) - 491 non-contrast head CT studies, each read by three senior
radiologists (reads.csv). Used here for VALIDATION ONLY: nothing is trained on it. The original site
(headctstudy.qure.ai) no longer resolves; the files are still served from Qure's S3 bucket (S3_BASE).

Reference standard: majority (>= 2 of 3) of R1/R2/R3 per finding, as in the paper.

Series rule (per study; mirrors the paper's "non-contrast axial series with soft reconstruction kernel, resampled
to ~5 mm"):
  1. drop localisers, series with < 10 images, bone/sharp kernels or descriptions (BONE, BONEPLUS, EC, DETAIL,
     CHST, HRCT, PNS) and contrast series (POST, CONTRAST unless PRE CONTRAST, C+, D3D, ORAL/IV, "C", "C THIN");
  2. prefer slice thickness 4-6 mm (the RSNA training regime), then 2.5-4 / 6-8 mm, then thin (< 2.5 mm, which
     head.analyze averages into ~5 mm slabs);
  3. then descriptions saying PLAIN / PRE CONTRAST, then soft/standard kernels, then more images.

Thresholds: one third of the evaluated studies (stratified by rarest positive subtype, seed 2018) is a
development split. Per finding, the highest threshold with sensitivity >= 0.90 (standard) and >= 0.95
(high_sensitivity, the shipped default) on that split are the operating points in ct/app/head.py; sensitivity/
specificity are reported on the other two thirds only. AUC is
threshold-free, so it is reported on all evaluated studies (comparable with Qure's 491-scan AUCs) and on the
test split.

Run on the VM (repo root on PYTHONPATH, head venv active, 6 threads):
  python ct/eval/eval_cq500.py download --data ~/work/head/data/cq500
  python ct/eval/eval_cq500.py predict  --data ~/work/head/data/cq500 --preds ~/work/head/cq500_predictions.csv
        (resumable; `--shard i/6` for i in 0..5 with HEAD_TORCH_THREADS=1 runs six single-thread processes)
  python ct/eval/eval_cq500.py thresholds --preds ... --target-sens 0.95  # -> head.OPERATING_POINTS
  python ct/eval/eval_cq500.py volume   --preds ... --sample 10   # TotalSegmentator reliability/time (optional)
  python ct/eval/eval_cq500.py thin     --preds ... --sample 30   # thin-series averaging check (optional)
  python ct/eval/eval_cq500.py report   --preds ... --out ct/eval/benchmarks/cq500.json [--upload]
  (--upload copies the predictions CSV and summary JSON to gs://careplix-labs-radai-models/artifacts/benchmarks/)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "ct"), str(ROOT)]

S3_BASE = "https://s3.ap-south-1.amazonaws.com/qure.headct.study"
GCS = "gs://careplix-labs-radai-models/artifacts/benchmarks"
SEED, DEV_FRACTION = 2018, 1 / 3  # target sensitivity per operating point: head.OPERATING_POINTS

# reads.csv column -> (CarePlix finding key or None, display name)
FINDINGS = {
    "ICH": ("any", "Intracranial haemorrhage (any)"),
    "IPH": ("intraparenchymal", "Intraparenchymal"),
    "IVH": ("intraventricular", "Intraventricular"),
    "SDH": ("subdural", "Subdural"),
    "EDH": ("epidural", "Extradural / epidural"),
    "SAH": ("subarachnoid", "Subarachnoid"),
    "CalvarialFracture": (None, "Calvarial fracture"),
    "MidlineShift": (None, "Midline shift"),
    "MassEffect": (None, "Mass effect"),
}

# Qure qER on CQ500 (n=491, majority of 3 reads). AUC (95% CI) and the high-sensitivity operating point from
# Table 4b of the arXiv version (1803.05854v2); the Lancet abstract gives the same AUCs to 2 dp. Qure chose their
# operating points on the same CQ500 ROC curves they report ("sensitivity ~ 0.9"), not on a held-out split.
QURE_CITATION = ("Chilamkurthy S, Ghosh R, Tanamala S, et al. Deep learning algorithms for detection of critical "
                 "findings in head CT scans: a retrospective study. Lancet 2018;392(10162):2388-96. "
                 "doi:10.1016/S0140-6736(18)31645-3 (Table 4b in arXiv:1803.05854v2)")
QURE = {
    "ICH": {"auc": 0.9419, "auc_ci": [0.9187, 0.9651], "sens": 0.9463, "spec": 0.7098},
    "IPH": {"auc": 0.9544, "auc_ci": [0.9293, 0.9795], "sens": 0.9478, "spec": 0.8123},
    "IVH": {"auc": 0.9310, "auc_ci": [0.8654, 0.9965], "sens": 0.9286, "spec": 0.6652},
    "SDH": {"auc": 0.9521, "auc_ci": [0.9117, 0.9925], "sens": 0.9434, "spec": 0.7215},
    "EDH": {"auc": 0.9731, "auc_ci": [0.9113, 1.0000], "sens": 0.9231, "spec": 0.8828},
    "SAH": {"auc": 0.9574, "auc_ci": [0.9214, 0.9934], "sens": 0.9167, "spec": 0.8654},
    "CalvarialFracture": {"auc": 0.9624, "auc_ci": [0.9204, 1.0000], "sens": 0.9487, "spec": 0.8606},
    "MidlineShift": {"auc": 0.9697, "auc_ci": [0.9403, 0.9991], "sens": 0.9385, "spec": 0.8944},
    "MassEffect": {"auc": 0.9216, "auc_ci": [0.8883, 0.9548], "sens": 0.9055, "spec": 0.7335},
}

SERIES_RULE = ("Per study: drop localisers, series with <10 images, bone/sharp kernels or descriptions and "
               "contrast series; prefer slice thickness 4-6 mm (RSNA training regime), then 2.5-4/6-8 mm, then thin "
               "(<2.5 mm, averaged by head.analyze into ~5 mm slabs); then PLAIN/PRE CONTRAST descriptions, "
               "soft/standard kernels, more images. Mirrors Qure's 'non-contrast axial series, soft kernel, ~5 mm'.")
SHARP_KERNELS = {"BONE", "BONEPLUS", "EC", "DETAIL", "CHST", "LUNG"}
SHARP_DESC = re.compile(r"BONE|HRCT|DETAIL|PNS|ORBIT|LUNG", re.I)
CONTRAST_DESC = re.compile(r"POST|CONTRAST|C\+|D3D|ORAL|\bIV\b|ANGIO|\bCTA\b|^C(\s+THIN)?$", re.I)
PLAIN_DESC = re.compile(r"PLAIN|PRE\s*CONTRAST|NON.?CON", re.I)
SOFT_KERNELS = {"SOFT", "STANDARD", "SA", "SB"}


# ------------------------------------------------------------------ data
def download(data: Path) -> None:
    (data / "zips").mkdir(parents=True, exist_ok=True)
    if not (data / "reads.csv").exists():
        subprocess.run(["curl", "-sSfL", "-o", str(data / "reads.csv"), f"{S3_BASE}/reads.csv"], check=True)
    urls = [f"{S3_BASE}/CQ500-CT-{i}.zip" for i in range(491)
            if not zipfile.is_zipfile(data / "zips" / f"CQ500-CT-{i}.zip")]
    if not urls:
        return
    (data / "urls.txt").write_text("\n".join(urls) + "\n")
    if shutil.which("aria2c"):
        subprocess.run(["aria2c", "-i", str(data / "urls.txt"), "-d", str(data / "zips"), "-j", "6", "-x", "2", "-c",
                        "--auto-file-renaming=false", "--console-log-level=warn", "--summary-interval=0"], check=False)
    else:
        for u in urls:
            subprocess.run(["curl", "-sSfL", "-o", str(data / "zips" / u.rsplit("/", 1)[1]), u], check=False)


def majority(data: Path) -> dict[str, dict[str, int]]:
    out = {}
    with open(data / "reads.csv") as fh:
        for row in csv.DictReader(fh):
            out[row["name"]] = {k: int(sum(int(row[f"R{r}:{k}"]) for r in (1, 2, 3)) >= 2) for k in FINDINGS}
            out[row["name"]]["category"] = row["Category"]
    return out


def survey(zp: Path) -> list[dict]:
    import pydicom

    z = zipfile.ZipFile(zp)
    groups: dict[str, list[str]] = {}
    for n in z.namelist():
        if not n.endswith("/"):
            groups.setdefault(n.rsplit("/", 1)[0], []).append(n)
    rows = []
    for folder, names in groups.items():
        ds = pydicom.dcmread(io.BytesIO(z.read(sorted(names)[len(names) // 2])), stop_before_pixels=True, force=True)
        try:
            thk = float(getattr(ds, "SliceThickness", 0) or 0)
        except (TypeError, ValueError):
            thk = 0.0
        rows.append({"folder": folder, "n": len(names), "thickness": thk,
                     "kernel": str(getattr(ds, "ConvolutionKernel", "") or "").upper(),
                     "desc": str(getattr(ds, "SeriesDescription", "") or folder.rsplit("/", 1)[-1]),
                     "imagetype": "\\".join(getattr(ds, "ImageType", []) or [])})
    return rows


def choose_series(rows: list[dict], thin_only: bool = False) -> dict | None:
    """SERIES_RULE; `thin_only` picks the best thin (< 2.5 mm) series instead (thin-path consistency check)."""
    ok = []
    for r in rows:
        d = r["desc"].strip()
        if r["n"] < 10 or "LOCALIZER" in r["imagetype"].upper():
            continue
        if r["kernel"] in SHARP_KERNELS or SHARP_DESC.search(d):
            continue
        if CONTRAST_DESC.search(d) and not re.search(r"PRE\s*CONTRAST", d, re.I):
            continue
        t = r["thickness"]
        band = 0 if 4 <= t <= 6 else 1 if (2.5 <= t < 4 or 6 < t <= 8) else 2 if 0 < t < 2.5 else 3
        if thin_only and band != 2:
            continue
        ok.append(((band, 0 if PLAIN_DESC.search(d) else 1, 0 if r["kernel"] in SOFT_KERNELS else 1, -r["n"]), r))
    return min(ok, key=lambda x: x[0])[1] if ok else None


def _extract(zp: Path, folder: str, dest: str) -> None:
    with zipfile.ZipFile(zp) as z:
        for n in z.namelist():
            if n.rsplit("/", 1)[0] == folder and not n.endswith("/"):
                z.extract(n, dest)


# ------------------------------------------------------------------ inference
PRED_FIELDS = ["scan", "category", "series", "kernel", "thickness", "n_images", "spacing_z", "slab_k", "n_slabs",
               *[f"p_{lab}" for lab in ("any", "epidural", "intraparenchymal", "intraventricular", "subarachnoid",
                                        "subdural")],
               "load_s", "model_s", "error"]


def predict(data: Path, preds: Path, limit: int | None = None, shard: str = "0/1") -> None:
    """Score every study; resumable. `--shard i/n` runs every n-th study into <preds stem>.part<i>.csv so that
    e.g. 6 processes x 1 thread share the 6-thread budget (on a busy shared VM this beats 1 x 6 threads)."""
    import torch

    torch.set_num_threads(int(os.environ.get("HEAD_TORCH_THREADS", "6")))
    from app import head
    from app.series import load_dir

    si, sn = (int(v) for v in shard.split("/"))
    done = {r["scan"] for r in read_preds(preds)}  # across all shards, so the shard count can change on resume
    if sn > 1:
        preds = preds.with_name(f"{preds.stem}.part{si}.csv")
    labels = majority(data)
    new = not preds.exists()
    fh = open(preds, "a", newline="")
    w = csv.DictWriter(fh, fieldnames=PRED_FIELDS)
    if new:
        w.writeheader()
    scans = sorted(labels, key=lambda s: int(s.rsplit("-", 1)[1]))[:limit]
    for i, scan in enumerate(scans):
        if scan in done or i % sn != si:
            continue
        row = {"scan": scan, "category": labels[scan]["category"], "error": ""}
        zp = data / "zips" / f"{scan}.zip"
        tmp = tempfile.mkdtemp(prefix="cq500-")
        try:
            if not zipfile.is_zipfile(zp):
                raise ValueError("archive missing or corrupt (no zip central directory)")
            pick = choose_series(survey(zp))
            if pick is None:
                raise ValueError("no non-contrast soft-kernel axial series")
            row.update(series=pick["folder"].rsplit("/", 1)[-1], kernel=pick["kernel"], thickness=pick["thickness"],
                       n_images=pick["n"])
            t0 = time.monotonic()
            _extract(zp, pick["folder"], tmp)
            s = load_dir(tmp)
            row["load_s"] = round(time.monotonic() - t0, 2)
            t0 = time.monotonic()
            r = head.predict_ich(s)
            row["model_s"] = round(time.monotonic() - t0, 2)
            row.update(spacing_z=round(float(s.spacing[0]), 3), slab_k=r["k"], n_slabs=r["n_slabs"],
                       **{f"p_{lab}": round(float(p), 6) for lab, p in zip(head.LABELS, r["series"])})
        except Exception as e:  # noqa: BLE001 - recorded per scan, excluded from metrics
            row["error"] = f"{type(e).__name__}: {str(e)[:160]}"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        w.writerow(row)
        fh.flush()
        print(f"[{i + 1}/{len(scans)}] {scan} {row.get('series', '')} k={row.get('slab_k', '')} "
              f"p_any={row.get('p_any', '')} {row.get('model_s', '')}s {row['error']}", flush=True)
    fh.close()


def volume(data: Path, preds: Path, out: Path, sample: int) -> None:
    """TotalSegmentator cerebral_bleed on a sample of flagged test-split studies: reliability and CPU time."""
    from app import head
    from app.series import load_dir

    rows = [r for r in read_preds(preds) if not r["error"]]
    dev = dev_split(rows, majority(data))
    flagged = [r for r in rows if r["scan"] not in dev and float(r["p_any"]) >= head.THRESHOLDS["any"]]
    rng = np.random.default_rng(SEED)
    pick = [flagged[i] for i in sorted(rng.choice(len(flagged), min(sample, len(flagged)), replace=False))]
    labels = majority(data)
    res = []
    for r in pick:
        tmp = tempfile.mkdtemp(prefix="cq500v-")
        rec = {"scan": r["scan"], "IPH": labels[r["scan"]]["IPH"], "ICH": labels[r["scan"]]["ICH"]}
        try:
            zp = data / "zips" / f"{r['scan']}.zip"
            with zipfile.ZipFile(zp) as z:
                folder = next(n.rsplit("/", 1)[0] for n in z.namelist() if n.rsplit("/", 2)[-2] == r["series"])
            _extract(zp, folder, tmp)
            s = load_dir(tmp)
            t0 = time.monotonic()
            ml, _ = head.bleed_volume_ml(s)
            rec.update(volume_ml=ml, seconds=round(time.monotonic() - t0, 2), state="completed")
        except Exception as e:  # noqa: BLE001
            rec.update(state="failed", error=f"{type(e).__name__}: {str(e)[:160]}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        print(rec, flush=True)
        res.append(rec)
    out.write_text(json.dumps(res, indent=1))


def thin(data: Path, preds: Path, out: Path, sample: int) -> None:
    """Thin-series path check: studies scored on a native ~5 mm series are re-scored from their thin (<2.5 mm)
    plain series, which head.analyze averages into ~5 mm slabs. Half ICH-positive, half negative."""
    import torch

    torch.set_num_threads(int(os.environ.get("HEAD_TORCH_THREADS", "6")))
    from app import head
    from app.series import load_dir

    labels = majority(data)
    rows = [r for r in read_preds(preds) if not r["error"] and r["slab_k"] == "1"]
    rng = np.random.default_rng(SEED)
    pos = [r for r in rows if labels[r["scan"]]["ICH"]]
    neg = [r for r in rows if not labels[r["scan"]]["ICH"]]
    res = []
    for group in (pos, neg):
        for j in rng.permutation(len(group)):
            if sum(1 for x in res if x["ICH"] == labels[group[j]["scan"]]["ICH"]) >= sample // 2:
                break
            r = group[j]
            zp = data / "zips" / f"{r['scan']}.zip"
            pick = choose_series(survey(zp), thin_only=True)
            if pick is None:
                continue
            tmp = tempfile.mkdtemp(prefix="cq500t-")
            try:
                _extract(zp, pick["folder"], tmp)
                s = load_dir(tmp)
                t0 = time.monotonic()
                p = head.predict_ich(s)
                rec = {"scan": r["scan"], "ICH": labels[r["scan"]]["ICH"], "thin_series": pick["desc"],
                       "spacing_z": round(float(s.spacing[0]), 3), "slab_k": p["k"], "n_slabs": p["n_slabs"],
                       "model_s": round(time.monotonic() - t0, 2),
                       **{f"thin_p_{lab}": float(v) for lab, v in zip(head.LABELS, p["series"])},
                       **{f"native_p_{lab}": float(r[f"p_{lab}"]) for lab in head.LABELS}}
                res.append(rec)
                print(r["scan"], rec["ICH"], round(rec["native_p_any"], 3), round(rec["thin_p_any"], 3), flush=True)
            except Exception as e:  # noqa: BLE001
                print(r["scan"], "failed", type(e).__name__, str(e)[:120], flush=True)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    out.write_text(json.dumps(res, indent=1))


def timing(data: Path, preds: Path, out: Path, sample: int) -> None:
    """End-to-end service path on one process with HEAD_TORCH_THREADS threads: series zip bytes -> load_zip ->
    head.analyze (bleed volume off), first call excluded as warm-up (model load)."""
    import torch

    torch.set_num_threads(int(os.environ.get("HEAD_TORCH_THREADS", "6")))
    from app import head
    from app.series import load_zip

    rows = [r for r in read_preds(preds) if not r["error"]]
    rng = np.random.default_rng(SEED + 1)
    pick = [rows[i] for i in rng.choice(len(rows), min(sample + 1, len(rows)), replace=False)]
    res = []
    for n, r in enumerate(pick):
        zp = data / "zips" / f"{r['scan']}.zip"
        buf = io.BytesIO()
        with zipfile.ZipFile(zp) as z, zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as w:
            folder = next(m.rsplit("/", 1)[0] for m in z.namelist() if m.rsplit("/", 2)[-2] == r["series"])
            for m in z.namelist():
                if m.rsplit("/", 1)[0] == folder and not m.endswith("/"):
                    w.writestr(m.rsplit("/", 1)[1], z.read(m))
        t0 = time.monotonic()
        tmp = tempfile.mkdtemp(prefix="cq500z-")
        try:
            s = load_zip(buf.getvalue(), tmp)
            t1 = time.monotonic()
            res_a = head.analyze(s)
            t2 = time.monotonic()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        rec = {"scan": r["scan"], "slices": int(len(s.hu)), "slab_k": int(r["slab_k"]),
               "load_s": round(t1 - t0, 2), "analyze_s": round(t2 - t1, 2), "total_s": round(t2 - t0, 2),
               "warmup": n == 0, "threads": torch.get_num_threads(),
               "flags": [f["name"] for f in res_a["findings"] if f["flag"]]}
        print(rec, flush=True)
        res.append(rec)
    out.write_text(json.dumps(res, indent=1))


# ------------------------------------------------------------------ metrics
def read_preds(preds: Path) -> list[dict]:
    """The predictions CSV plus any <stem>.part<i>.csv shards (later rows win), sorted by scan number."""
    rows: dict[str, dict] = {}
    for p in [preds, *sorted(preds.parent.glob(f"{preds.stem}.part*.csv"))]:
        if p.exists():
            with open(p) as fh:
                rows.update({r["scan"]: r for r in csv.DictReader(fh)})
    return sorted(rows.values(), key=lambda r: int(r["scan"].rsplit("-", 1)[1]))


def merge_preds(preds: Path) -> None:
    rows = read_preds(preds)
    with open(preds, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=PRED_FIELDS)
        w.writeheader()
        w.writerows(rows)


def dev_split(rows: list[dict], labels: dict) -> set[str]:
    """Deterministic stratified third: strata = rarest positive haemorrhage subtype (else ICH/negative)."""
    rng = np.random.default_rng(SEED)
    strata: dict[str, list[str]] = {}
    for r in sorted(rows, key=lambda r: int(r["scan"].rsplit("-", 1)[1])):
        lab = labels[r["scan"]]
        key = next((k for k in ("EDH", "IVH", "SDH", "SAH", "IPH", "ICH") if lab[k]), "neg")
        strata.setdefault(key, []).append(r["scan"])
    dev = set()
    for key, scans in sorted(strata.items()):
        scans = list(rng.permutation(scans))
        dev.update(scans[: int(round(len(scans) * DEV_FRACTION))])
    return dev


def report(data: Path, preds: Path, out: Path, volume_json: Path | None, upload: bool) -> dict:
    from training.metrics import at_threshold, auc_ci, threshold_for_sensitivity

    from app import head

    labels = majority(data)
    allrows = read_preds(preds)
    rows = [r for r in allrows if not r["error"]]
    failed = [{"scan": r["scan"], "error": r["error"]} for r in allrows if r["error"]]
    dev = dev_split(rows, labels)
    findings, dev_thresholds = {}, {}
    for col, (key, name) in FINDINGS.items():
        y_all = np.array([labels[r["scan"]][col] for r in rows])
        entry = {"finding": name, "reference": "majority of 3 radiologists (reads.csv)",
                 "n": int(len(rows)), "positives": int(y_all.sum()),
                 "qure_qer": {**QURE[col], "n": 491, "source": "Table 4b / Lancet abstract",
                              "operating_point_note": "chosen on CQ500 itself (sensitivity ~0.9)"}}
        if key is None:
            entry["careplix"] = "no CarePlix model yet"
            findings[col] = entry
            continue
        s_all = np.array([float(r[f"p_{key}"]) for r in rows])
        is_dev = np.array([r["scan"] in dev for r in rows])
        yd, sd, yt, st = y_all[is_dev], s_all[is_dev], y_all[~is_dev], s_all[~is_dev]
        auc, lo, hi = auc_ci(y_all, s_all)
        tauc, tlo, thi = auc_ci(yt, st)
        dev_thr = threshold_for_sensitivity(yd, sd, head.TARGET_SENS)
        dev_thresholds[key] = round(dev_thr, 6)
        thr = float(head.THRESHOLDS[key])
        m = at_threshold(yt, st, thr)
        md = at_threshold(yd, sd, thr)
        entry["careplix"] = {
            "auc": round(auc, 4), "auc_ci": [round(lo, 4), round(hi, 4)], "n": int(len(y_all)),
            "positives": int(y_all.sum()),
            "test": {"auc": round(tauc, 4), "auc_ci": [round(tlo, 4), round(thi, 4)], "n": int(len(yt)),
                     "positives": int(yt.sum()), "threshold": thr,
                     "sens": round(m["sensitivity"], 4), "sens_ci": [round(v, 4) for v in m["sensitivity_ci"]],
                     "spec": round(m["specificity"], 4), "spec_ci": [round(v, 4) for v in m["specificity_ci"]],
                     "tp": m["tp"], "fn": m["fn"], "tn": m["tn"], "fp": m["fp"]},
            "dev": {"n": int(len(yd)), "positives": int(yd.sum()),
                    f"threshold_at_sens_{head.TARGET_SENS:.2f}": round(dev_thr, 6),
                    "sens": round(md["sensitivity"], 4), "spec": round(md["specificity"], 4)},
            "operating_points": {},
        }
        for op_name, (target, thrs) in head.OPERATING_POINTS.items():
            mo = at_threshold(yt, st, float(thrs[key]))
            entry["careplix"]["operating_points"][op_name] = {
                "dev_target_sensitivity": target, "threshold": float(thrs[key]),
                "test_sens": round(mo["sensitivity"], 4), "test_sens_ci": [round(v, 4) for v in mo["sensitivity_ci"]],
                "test_spec": round(mo["specificity"], 4), "test_spec_ci": [round(v, 4) for v in mo["specificity_ci"]],
                "tp": mo["tp"], "fn": mo["fn"], "tn": mo["tn"], "fp": mo["fp"]}
        # headline fields as requested: AUC on all studies, sens/spec on the held-out test split
        entry.update(auc=entry["careplix"]["auc"], auc_ci=entry["careplix"]["auc_ci"], threshold=thr,
                     sens=entry["careplix"]["test"]["sens"], sens_ci=entry["careplix"]["test"]["sens_ci"],
                     spec=entry["careplix"]["test"]["spec"], spec_ci=entry["careplix"]["test"]["spec_ci"],
                     test_n=int(len(yt)), test_positives=int(yt.sum()))
        findings[col] = entry
    mismatch = {k: (head.THRESHOLDS[k], v) for k, v in dev_thresholds.items() if abs(head.THRESHOLDS[k] - v) > 1e-4}
    load = np.array([float(r["load_s"]) for r in rows])
    model = np.array([float(r["model_s"]) for r in rows])
    k = np.array([int(r["slab_k"]) for r in rows])
    timing = {"benchmark_run": {
        "how": "full CQ500 pass as 6 single-thread processes (first 18 studies: 2 processes x 3 threads) on a "
               "shared 16-vCPU VM at load ~25-46, so these are roughly 1-thread times under heavy contention",
        "cpu_model": _cpu_model(),
        "ich_model_seconds_1_thread": {"median": round(float(np.median(model)), 2),
                                       "mean": round(float(model.mean()), 2),
                                       "p90": round(float(np.percentile(model, 90)), 2)},
        "native_5mm_median": round(float(np.median(model[k == 1])), 2) if (k == 1).any() else None,
        "thin_averaged_median": round(float(np.median(model[k > 1])), 2) if (k > 1).any() else None,
        "dicom_load_seconds_median": round(float(np.median(load)), 2),
        "slabs_per_scan_median": float(np.median([int(r["n_slabs"]) for r in rows]))}}
    tj = preds.with_name("cq500_timing.json")
    if tj.exists():
        t = [x for x in json.loads(tj.read_text()) if not x["warmup"]]
        timing["service_path"] = {
            "how": f"one process, {t[0].get('threads', 4)} torch threads, same shared VM (load ~37 on 16 vCPU): "
                   "series zip bytes -> load_zip -> head.analyze (bleed volume off), model already loaded",
            "n": len(t), "total_seconds_median": round(float(np.median([x["total_s"] for x in t])), 1),
            "total_seconds_max": round(float(np.max([x["total_s"] for x in t])), 1),
            "analyze_seconds_median": round(float(np.median([x["analyze_s"] for x in t])), 1),
            "load_seconds_median": round(float(np.median([x["load_s"] for x in t])), 1),
            "slices_median": float(np.median([x["slices"] for x in t]))}
    vol = None
    if volume_json and volume_json.exists():
        v = json.loads(volume_json.read_text())
        ok = [x for x in v if x["state"] == "completed"]
        vol = {"model": "TotalSegmentator cerebral_bleed (Task150, nnU-Net 3d_fullres), CPU",
               "default": "HEAD_BLEED_VOLUME=off (minutes per scan would delay the ICH flag)",
               "runs": v, "completed": len(ok), "failed": len(v) - len(ok),
               "seconds_median": round(float(np.median([x["seconds"] for x in ok])), 1) if ok else None,
               "note": "CQ500 has no volume ground truth: this checks that it runs and how long it takes"}
    thin_check = None
    thin_json = preds.with_name("cq500_thin.json")
    if thin_json.exists():
        from sklearn.metrics import roc_auc_score

        t = json.loads(thin_json.read_text())
        y = np.array([x["ICH"] for x in t])
        a, b = np.array([x["native_p_any"] for x in t]), np.array([x["thin_p_any"] for x in t])
        thr = float(head.THRESHOLDS["any"])
        thin_check = {
            "what": "same studies scored from the native ~5 mm series and from the thin (<2.5 mm) plain series "
                    "averaged by head.analyze into ~5 mm slabs (any-ICH score)",
            "n": len(t), "ich_positive": int(y.sum()),
            "pearson_r": round(float(np.corrcoef(a, b)[0, 1]), 4),
            "median_abs_diff": round(float(np.median(np.abs(a - b))), 4),
            "auc_native": round(float(roc_auc_score(y, a)), 4) if 0 < y.sum() < len(y) else None,
            "auc_thin_averaged": round(float(roc_auc_score(y, b)), 4) if 0 < y.sum() < len(y) else None,
            "flag_agreement_at_threshold": round(float(np.mean((a >= thr) == (b >= thr))), 4),
            "model_seconds_median_thin": round(float(np.median([x["model_s"] for x in t])), 2)}
    series_counts: dict[str, int] = {}
    for r in rows:
        band = "native ~5 mm" if int(r["slab_k"]) == 1 else f"thin averaged (k={r['slab_k']})"
        series_counts[band] = series_counts.get(band, 0) + 1
    summary = {
        "benchmark": "CQ500 head CT (Qure.ai), CarePlix head_ct module vs Qure qER",
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "dataset": {"name": "CQ500", "licence": "CC BY-NC-SA 4.0", "use": "validation only (no training/tuning "
                    "except the threshold development split)", "source": S3_BASE,
                    "studies_in_reads_csv": len(labels), "studies_evaluated": len(rows), "failed": failed,
                    "series_rule": SERIES_RULE, "series_used": series_counts},
        "split": {"seed": SEED, "dev_studies": len(dev), "test_studies": len(rows) - len(dev),
                  "rule": "stratified by rarest positive subtype (EDH>IVH>SDH>SAH>IPH>ICH>negative), 1/3 dev"},
        "operating_point": head.OPERATING_POINT,
        "operating_points": {k: {"dev_target_sensitivity": t, "thresholds": thr}
                             for k, (t, thr) in head.OPERATING_POINTS.items()},
        "thresholds_shipped": head.THRESHOLDS, "thresholds_from_dev_now": dev_thresholds,
        "thresholds_match_dev": not mismatch,
        "findings": findings,
        "timing_per_scan": timing,
        "bleed_volume": vol,
        "thin_series_check": thin_check,
        "models": {
            head.ICH_REPO: {"revision": head.ICH_MODEL_REVISION, "code": f"skp@{head.ICH_CODE_REVISION}",
                            "licence": "MIT", "training_data": "RSNA 2019 Intracranial Hemorrhage Detection",
                            "mirror": "gs://careplix-labs-radai-models/plain/ct-head-hemorrhage-detection/"
                                      f"{head.ICH_MODEL_REVISION}/"},
            head.BLEED_MODEL: {"version": head._totalseg_version(), "licence": "Apache-2.0 (code and the free "
                               "cerebral_bleed task weights)",
                               "mirror": "gs://careplix-labs-radai-models/plain/totalsegmentator-cerebral_bleed/"
                                         "v2.18.0/ (TOTALSEG_HOME_DIR layout)"},
        },
        "qure_citation": QURE_CITATION,
        "caveats": [
            "CQ500 is used for validation only; the ICH model was trained on RSNA 2019 data, never on CQ500.",
            "Thresholds were chosen on a held-out third of CQ500; sensitivity/specificity are reported on the other "
            "two thirds (Qure picked their operating points on the full CQ500 ROC, so their sens/spec are "
            "optimistic by construction). AUCs are threshold-free and reported on all evaluated studies.",
            "Qure's numbers are as published (2018, their own evaluation); ours are measured here. Same studies and "
            "same majority-vote reference, but different series handling and possibly different excluded studies.",
            "Small positive counts (epidural 13, intraventricular 28) give wide CIs; the dev-split thresholds rest "
            "on 4 (epidural), 10 (intraventricular) and 19 (subdural) development positives. At the standard point "
            "(>= 0.90 dev sensitivity) they transferred poorly for intraventricular and subdural (test sensitivity "
            "~0.71-0.72). The high_sensitivity point (>= 0.95 dev sensitivity, the product's declared triage point, "
            "the same rule the TB heads use) was added after those test results had been seen, so it is post-hoc; "
            "neither set was tuned on the test split. A production operating point needs a larger development set "
            "(e.g. RSNA validation or local data).",
            "3 of 491 studies could not be scored and are excluded (all three ICH-negative by majority): "
            "CQ500-CT-120 (upstream zip truncated), CQ500-CT-163 (4 images only), CQ500-CT-336 (post-contrast "
            "series only). Qure's figures are on all 491.",
            "463 studies used a native ~5 mm series; 25 had only a thin plain series, averaged into ~5 mm slabs. "
            "A paired thin-vs-native consistency check was not run (shared-VM CPU budget).",
            "CQ500 chronic bleeds count as positive (paper's definition); the RSNA-trained model may treat them "
            "differently.",
            "Calvarial fracture, midline shift and mass effect: no CarePlix model yet.",
            "Research prototype, not a medical device; not validated prospectively.",
        ],
    }
    if mismatch:
        summary["caveats"].insert(0, f"head.THRESHOLDS differ from the dev-split thresholds: {mismatch}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=1) + "\n")
    print(table(summary))
    if upload:
        merge_preds(preds)
        subprocess.run(["gcloud", "storage", "cp", str(preds), f"{GCS}/cq500_predictions.csv"], check=True)
        subprocess.run(["gcloud", "storage", "cp", str(out), f"{GCS}/cq500.json"], check=True)
    return summary


def table(summary: dict) -> str:
    lines = [f"{'Finding':34} {'n':>4} {'pos':>4}  {'CarePlix AUC (95% CI)':24} {'sens/spec @thr (test)':22} "
             f"{'Qure qER AUC (95% CI)':24}"]
    for col, e in summary["findings"].items():
        q = e["qure_qer"]
        qs = f"{q['auc']:.3f} ({q['auc_ci'][0]:.3f}-{q['auc_ci'][1]:.3f})"
        if isinstance(e["careplix"], str):
            lines.append(f"{e['finding']:34} {e['n']:>4} {e['positives']:>4}  {e['careplix']:24} {'':22} {qs:24}")
        else:
            c = e["careplix"]
            lines.append(f"{e['finding']:34} {e['n']:>4} {e['positives']:>4}  "
                         f"{c['auc']:.3f} ({c['auc_ci'][0]:.3f}-{c['auc_ci'][1]:.3f})   "
                         f"{c['test']['sens']:.2f}/{c['test']['spec']:.2f} @{c['test']['threshold']:.3f}     {qs:24}")
    return "\n".join(lines)


def _cpu_model() -> str:
    try:
        return next(ln.split(":", 1)[1].strip() for ln in open("/proc/cpuinfo") if ln.startswith("model name"))
    except Exception:  # noqa: BLE001
        return platform.processor()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["download", "predict", "volume", "thin", "timing", "report", "thresholds"])
    ap.add_argument("--data", type=Path, default=Path("~/work/head/data/cq500").expanduser())
    ap.add_argument("--preds", type=Path, default=Path("~/work/head/cq500_predictions.csv").expanduser())
    ap.add_argument("--volume-json", type=Path, default=Path("~/work/head/cq500_volume.json").expanduser())
    ap.add_argument("--out", type=Path, default=ROOT / "ct/eval/benchmarks/cq500.json")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sample", type=int, default=20)
    ap.add_argument("--shard", default="0/1", help="i/n: run every n-th study (for parallel processes)")
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--target-sens", type=float, default=0.95, help="thresholds step: development sensitivity target")
    a = ap.parse_args()
    if a.step == "download":
        download(a.data)
    elif a.step == "predict":
        predict(a.data, a.preds, a.limit, a.shard)
    elif a.step == "volume":
        volume(a.data, a.preds, a.volume_json, a.sample)
    elif a.step == "thin":
        thin(a.data, a.preds, a.preds.with_name("cq500_thin.json"), a.sample)
    elif a.step == "timing":
        timing(a.data, a.preds, a.preds.with_name("cq500_timing.json"), a.sample)
    elif a.step == "thresholds":  # print the dev-split operating points to paste into head.THRESHOLDS
        from training.metrics import threshold_for_sensitivity

        labels = majority(a.data)
        rows = [r for r in read_preds(a.preds) if not r["error"]]
        dev = dev_split(rows, labels)
        d = [r for r in rows if r["scan"] in dev]
        out = {key: round(threshold_for_sensitivity(np.array([labels[r["scan"]][col] for r in d]),
                                                    np.array([float(r[f"p_{key}"]) for r in d]), a.target_sens), 6)
               for col, (key, _) in FINDINGS.items() if key}
        print(json.dumps({"dev_studies": len(d), "thresholds": out}, indent=1))
    else:
        report(a.data, a.preds, a.out, a.volume_json, a.upload)


if __name__ == "__main__":
    main()
