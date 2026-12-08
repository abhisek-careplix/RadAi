"""NIH ChestX-ray14 benchmark: per-finding AUC for every chest X-ray multi-finding engine on the official test split.

Engines (outputs mapped to the 14 CXR14 labels; the mapping table is written into the summary JSON):
  xraydar      X-Raydar CV, 3-scale Inception v3 (api/app/models/xraydar.py). Trained on UK NHS data: CXR14 is
               an external test set for it. Several CXR14 labels have no X-Raydar equivalent and use a proxy.
  xrv_dn121    TorchXRayVision densenet121-res224-all (api/app/models/xrv.py preprocessing).
  xrv_rn50     TorchXRayVision resnet50-res512-all.
               Both XRV models were trained on NIH data with XRV's own random patient split, not the official
               split, so official test images may have been in their training data: their numbers are optimistic.
  medsiglip    MedSigLIP-448 zero-shot (api/app/models/medsiglip.py): softmax over a "present" / "absent" prompt
               pair. The product's prompt pair is used where one exists; benchmark-only pairs cover the rest.

Data (NIH Clinical Center, Wang et al. CVPR 2017): Data_Entry_2017_v2020.csv, test_list.txt and the PNGs from the
12 Box tarballs (batch_download_zips.py), under --nih-dir. Only the official test split is used. --subset N draws
a stratified random subset (stratum = the image's rarest positive label, or No Finding; proportional allocation,
fixed seed) when the full 25,596 images are too slow on CPU.

Every engine's raw outputs are cached in chunks under --cache-dir, so an interrupted run resumes where it stopped.
Summary JSON goes to --out (no per-image data). Per-image scores go to --predictions (keep that out of the repo).

Engines run one after another; each shards the images over single-thread worker processes (6 threads in total),
which wastes far less time than one 6-thread process when the CPU is shared with other jobs.

Usage (on the VM):
  OMP_NUM_THREADS=6 DEVICE=cpu XRAYDAR_ID=~/work/cxr/models/xraydar-cv MEDSIGLIP_ID=~/work/cxr/models/medsiglip-448 \
  python training/eval/eval_cxr14.py --nih-dir ~/work/cxr/data/nih --images-dir ~/work/cxr/data/nih/extract/images \
      --engines xrv_dn121,xrv_rn50,xraydar,medsiglip --subset 6000 --cache-dir ~/work/cxr/cache \
      --out training/eval/benchmarks/cxr14.json --predictions ~/work/cxr/cxr14_predictions.csv
  Add --report-only to rebuild the JSON from the cache without running any model.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import platform
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image

HERE = Path(__file__).resolve().parent
RADAI = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(RADAI / "api"))
from metrics import at_threshold, auc_ci  # noqa: E402

LABELS = ["Atelectasis", "Cardiomegaly", "Effusion", "Infiltration", "Mass", "Nodule", "Pneumonia",
          "Pneumothorax", "Consolidation", "Edema", "Emphysema", "Fibrosis", "Pleural_Thickening", "Hernia"]

# CXR14 label -> engine outputs. Several outputs: the label score is their max. "direct" = same finding,
# "proxy" = nearest finding the engine has (fixed before looking at any test result).
XRAYDAR_MAP = {
    "Atelectasis": (["atelectasis"], "direct"),
    "Cardiomegaly": (["cardiomegaly"], "direct"),
    "Effusion": (["pleural_effusion"], "direct"),
    "Infiltration": (["consolidation", "ground_glass_opacification", "interstitial_shadowing"], "proxy"),
    "Mass": (["parenchymal_lesion"], "proxy"),
    "Nodule": (["parenchymal_lesion"], "proxy"),
    "Pneumonia": (["consolidation"], "proxy"),
    "Pneumothorax": (["pneumothorax"], "direct"),
    "Consolidation": (["consolidation"], "direct"),
    "Edema": (["interstitial_shadowing", "Pulmonary_bloodflow_redis."], "proxy"),
    "Emphysema": (["emphysema"], "direct"),
    "Fibrosis": (["interstitial_shadowing", "apical_changes"], "proxy"),
    "Pleural_Thickening": (["pleural_abnormality"], "proxy"),
    "Hernia": (["hernia"], "direct"),
}
XRV_MAP = {lab: ([lab], "direct") for lab in LABELS}  # XRV was trained with the CXR14 label set

# MedSigLIP prompt pairs. "product" = the pair in api/app/models/medsiglip.py PROMPTS (key in brackets).
MEDSIGLIP_PRODUCT = {"Effusion": "Pleural effusion", "Pneumothorax": "Pneumothorax", "Cardiomegaly": "Cardiomegaly",
                     "Consolidation": "Consolidation", "Mass": "Nodule or mass", "Nodule": "Nodule or mass"}
MEDSIGLIP_EXTRA = {
    "Atelectasis": ("chest x-ray showing atelectasis", "chest x-ray without atelectasis"),
    "Infiltration": ("chest x-ray showing lung infiltrates", "chest x-ray without lung infiltrates"),
    "Pneumonia": ("chest x-ray showing pneumonia", "chest x-ray without pneumonia"),
    "Edema": ("chest x-ray showing pulmonary edema", "chest x-ray without pulmonary edema"),
    "Emphysema": ("chest x-ray showing emphysema", "chest x-ray without emphysema"),
    "Fibrosis": ("chest x-ray showing pulmonary fibrosis", "chest x-ray without pulmonary fibrosis"),
    "Pleural_Thickening": ("chest x-ray showing pleural thickening", "chest x-ray without pleural thickening"),
    "Hernia": ("chest x-ray showing a hiatal hernia", "chest x-ray without a hiatal hernia"),
    "_abnormal": ("abnormal chest x-ray", "normal chest x-ray"),
}

ENGINES = {
    "xraydar": {"title": "X-Raydar CV (XNet38MS, 299/512/1024 Inception v3 ensemble)",
                "source": "huggingface.co/dnamodel/xraydar-cv (weights), github.com/x-raydar/x-raydar-cv (code)",
                "licence": "Warwick X-Raydar licence: academic research and non-clinical, non-commercial evaluation "
                           "only; 'research towards developing products for sale' counts as commercial use. "
                           "Commercial licence: Warwick Ventures.",
                "training_data": "~2.5M studies from six UK NHS hospitals (no NIH data): CXR14 is external.",
                "validation": "api/app/models/xraydar.py reproduces the official code exactly: on 6 NIH test PNGs "
                              "(wrapped as MONOCHROME2 DICOMs for the official img_clean) the preprocessed tensors "
                              "and the 38 averaged probabilities differed by 0.0 from x-raydar-cv@87b7fe3.",
                "batch": 4, "workers": 6, "threads": 1},
    "xrv_dn121": {"title": "TorchXRayVision densenet121-res224-all",
                  "source": "github.com/mlmed/torchxrayvision (weights nih-pc-chex-mimic_ch-google-openi-kaggle-rsna)",
                  "licence": "Code Apache-2.0; weights licence not stated by the authors.",
                  "training_data": "NIH ChestX-ray14 + PadChest, CheXpert, MIMIC-CXR, Google, OpenI, Kaggle, RSNA. "
                                   "XRV used its own random NIH split, so official test images may be in training: "
                                   "optimistic on CXR14.",
                  "batch": 16, "workers": 6, "threads": 1},
    "xrv_rn50": {"title": "TorchXRayVision resnet50-res512-all",
                 "source": "github.com/mlmed/torchxrayvision (weights pc-nih-rsna-siim-vin-resnet50-test512-e400)",
                 "licence": "Code Apache-2.0; weights licence not stated by the authors.",
                 "training_data": "PadChest, NIH ChestX-ray14, RSNA, SIIM, VinDr-CXR. Includes NIH with XRV's own "
                                  "split: optimistic on CXR14.",
                 "batch": 8, "workers": 6, "threads": 1},
    "medsiglip": {"title": "MedSigLIP-448 zero-shot (present vs absent prompt pair)",
                  "source": "google/medsiglip-448 (copy in gs://careplix-labs-radai-models/plain/medsiglip-448/)",
                  "licence": "Health AI Developer Foundations (HAI-DEF) terms of use.",
                  "training_data": "Google's medical image-text pretraining mix (includes public chest X-ray sets; "
                                   "the exact overlap with CXR14 is not published). Not trained on CXR14 labels.",
                  "batch": 4, "workers": 6, "threads": 1},
}


# ---------------------------------------------------------------------------------------------------------------
# Data

def load_test(nih: Path, images: Path, check_files: bool = True) -> pd.DataFrame:
    df = pd.read_csv(nih / "Data_Entry_2017_v2020.csv")
    test = set(Path(nih / "test_list.txt").read_text().split())
    df = df[df["Image Index"].isin(test)].copy()
    for lab in LABELS:
        df[lab] = df["Finding Labels"].str.split("|").apply(lambda xs, lab=lab: int(lab in xs))
    df["any_abnormality"] = (df["Finding Labels"] != "No Finding").astype(int)
    df["path"] = [str(images / f) for f in df["Image Index"]]
    missing = [p for p in df["path"] if not os.path.exists(p)] if check_files else []
    if missing:
        raise SystemExit(f"{len(missing)} test images missing under {images}, e.g. {missing[:3]}")
    return df.reset_index(drop=True)


def stratified_subset(df: pd.DataFrame, n: int, seed: int) -> pd.DataFrame:
    """Proportional stratified sample. Stratum = rarest positive label (test-set prevalence), or No Finding."""
    if n <= 0 or n >= len(df):
        return df
    prev = {lab: df[lab].sum() for lab in LABELS}
    order = sorted(LABELS, key=lambda lab: prev[lab])
    strata = df.apply(lambda r: next((lab for lab in order if r[lab]), "No Finding"), axis=1)
    sizes = strata.value_counts()
    quota = sizes * n / len(df)
    take = np.floor(quota).astype(int)
    for s in (quota - take).sort_values(ascending=False).index[: n - take.sum()]:  # largest remainder
        take[s] += 1
    rng = np.random.default_rng(seed)
    idx = []
    for s, k in take.items():
        members = np.where(strata.values == s)[0]
        idx.extend(rng.choice(members, size=int(k), replace=False).tolist())
    return df.iloc[sorted(idx)].reset_index(drop=True)


def open_image(path: str) -> Image.Image:
    im = Image.open(path)
    im.load()
    return im


# ---------------------------------------------------------------------------------------------------------------
# Engines: each returns (output names, fn(list[PIL]) -> N x K float array)

def engine_xraydar():
    from app.models import xraydar

    return list(xraydar.LABELS), xraydar.probs_batch


def _xrv_engine(weights: str, size: int):
    import torch
    import torchxrayvision as xrv
    from app.models import device

    m = xrv.models.get_model(weights).to(device()).eval()
    dev = device()

    def prep(im: Image.Image) -> np.ndarray:  # same steps as api/app/models/xrv.preprocess, at this model's size
        a = np.asarray(im.convert("L"), dtype=np.float32)
        a = xrv.datasets.normalize(a, 255)[None, ...]
        a = xrv.datasets.XRayCenterCrop()(a)
        return xrv.datasets.XRayResizer(size, engine="cv2")(a)

    def fn(ims):
        x = torch.from_numpy(np.stack([prep(im) for im in ims])).float().to(dev)
        with torch.inference_mode():
            return m(x).float().cpu().numpy()

    return list(m.pathologies), fn


def engine_xrv_dn121():
    import torch
    import torchxrayvision as xrv
    from app.models import device
    from app.models import xrv as api_xrv

    m = xrv.models.get_model("densenet121-res224-all").to(device()).eval()

    def fn(ims):  # the product's own preprocessing (api/app/models/xrv.preprocess)
        x = torch.from_numpy(np.stack([api_xrv.preprocess(im)[0] for im in ims])).float().to(device())
        with torch.inference_mode():
            return m(x).float().cpu().numpy()

    return list(m.pathologies), fn


def engine_xrv_rn50():
    return _xrv_engine("resnet50-res512-all", 512)


def engine_medsiglip():
    """Returns the L2-normalised image embedding; prompt scoring happens in score_medsiglip()."""
    import torch
    from app.models import device, medsiglip

    proc, m, _ = medsiglip.model()
    m.text_model = None  # this worker only embeds images; frees ~1.8 GB per worker

    def fn(ims):
        inputs = proc(images=[im.convert("RGB") for im in ims], return_tensors="pt").to(device())
        with torch.inference_mode():
            v = m.get_image_features(**inputs)
            v = getattr(v, "pooler_output", v)
            v = v / v.norm(dim=-1, keepdim=True)
        return v.float().cpu().numpy()

    return None, fn  # columns: emb0..embD-1, named once the first batch shows D


def medsiglip_prompts() -> dict[str, tuple[tuple[str, str], str]]:
    from app.models import medsiglip

    out = {}
    for lab in LABELS + ["_abnormal"]:
        if lab in MEDSIGLIP_PRODUCT:
            out[lab] = (medsiglip.PROMPTS[MEDSIGLIP_PRODUCT[lab]], f"product prompt [{MEDSIGLIP_PRODUCT[lab]}]")
        else:
            out[lab] = (MEDSIGLIP_EXTRA[lab], "benchmark-only prompt")
    return out


def score_medsiglip(emb: np.ndarray) -> dict[str, np.ndarray]:
    """Same arithmetic as medsiglip.analyze: softmax over (present, absent) of logit_scale * cosine."""
    import torch
    from app.models import device, medsiglip

    proc, m, _ = medsiglip.model()
    prompts = medsiglip_prompts()
    texts = [t for (pair, _) in prompts.values() for t in pair]
    tok = proc(text=texts, padding="max_length", return_tensors="pt").to(device())
    with torch.inference_mode():
        t = m.get_text_features(**tok)
        t = getattr(t, "pooler_output", t)
        t = (t / t.norm(dim=-1, keepdim=True)).float().cpu().numpy()
        scale = float(m.logit_scale.exp())
    logits = emb @ t.T * scale
    out = {}
    for i, lab in enumerate(prompts):
        d = logits[:, 2 * i] - logits[:, 2 * i + 1]
        out[lab] = 1 / (1 + np.exp(-d))  # 2-way softmax, present column
    return out


FACTORY = {"xraydar": engine_xraydar, "xrv_dn121": engine_xrv_dn121, "xrv_rn50": engine_xrv_rn50,
           "medsiglip": engine_medsiglip}


# ---------------------------------------------------------------------------------------------------------------
# Cached runs

def cached(cache: Path, engine: str) -> tuple[list[str], np.ndarray, list[str], float, int]:
    names, rows, cols, secs, n_timed = [], [], None, 0.0, 0
    for f in sorted(glob.glob(str(cache / engine / "*.npz"))):
        z = np.load(f, allow_pickle=False)
        names += z["names"].tolist()
        rows.append(z["out"])
        cols = z["cols"].tolist()
        secs += float(z["seconds"])
        n_timed += len(z["names"])
    out = np.concatenate(rows) if rows else np.zeros((0, 0), np.float32)
    return names, out, cols or [], secs, n_timed


def _work(engine: str, todo: list[tuple[str, str]], cache: Path, batch: int, threads: int, tag: str,
          log_every: int = 25) -> None:
    """One worker: its own model copy and `threads` intra-op threads. Chunks are named after their first image."""
    import torch

    torch.set_num_threads(threads)
    # The XRV weights hold millions of denormal floats (resnet50-res512-all: 22.7M, densenet121-res224-all: 2.6M);
    # x86 handles those ~20x slower. Flushing them to zero changed no output in our checks (max |diff| = 0 on
    # X-Raydar and MedSigLIP, identical XRV scores) and made resnet50-res512-all 24x faster on one thread.
    torch.set_flush_denormal(True)
    try:
        import cv2

        cv2.setNumThreads(1)  # XRV resizing; OpenCV otherwise starts one thread per core
    except ImportError:
        pass
    cols, fn = FACTORY[engine]()
    t_all = time.perf_counter()
    for k, i in enumerate(range(0, len(todo), batch)):
        chunk = todo[i: i + batch]
        t0 = time.perf_counter()
        out = np.asarray(fn([open_image(p) for _, p in chunk]), dtype=np.float32)  # timing includes decode
        secs = time.perf_counter() - t0
        names = cols if cols is not None else [f"emb{j}" for j in range(out.shape[1])]
        tmp = cache / engine / f".{chunk[0][0]}.tmp.npz"
        np.savez(tmp, names=np.array([n for n, _ in chunk]), out=out, cols=np.array(names), seconds=secs)
        os.replace(tmp, cache / engine / f"{chunk[0][0]}.npz")  # atomic: a killed run never leaves half a chunk
        if k % log_every == 0:
            n = i + len(chunk)
            el = time.perf_counter() - t_all
            print(f"[{engine} {tag}] {n}/{len(todo)}  {el / n:.2f} s/img/worker  "
                  f"eta {(len(todo) - n) * el / n / 60:.0f} min", flush=True)


def run_engine(engine: str, df: pd.DataFrame, cache: Path, batch: int, workers: int, threads: int) -> None:
    """Shard the images not yet cached over `workers` processes of `threads` threads each.

    On a shared, oversubscribed CPU, several 1-2 thread processes waste far less time in OpenMP barriers than one
    6-thread process, at the same total thread count.
    """
    import multiprocessing as mp

    done = set(cached(cache, engine)[0])
    todo = [(n, p) for n, p in zip(df["Image Index"], df["path"]) if n not in done]
    print(f"[{engine}] {len(done)} cached, {len(todo)} to run on {workers} x {threads} threads", flush=True)
    if not todo:
        return
    (cache / engine).mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    if workers <= 1:
        _work(engine, todo, cache, batch, threads, "w0")
    else:
        ctx = mp.get_context("spawn")
        procs = [ctx.Process(target=_work, args=(engine, todo[w::workers], cache, batch, threads, f"w{w}"))
                 for w in range(workers)]
        for pr in procs:  # staggered, so several workers never hold a half-loaded model at once
            pr.start()
            time.sleep(20)
        for pr in procs:
            pr.join()
        bad = [pr.exitcode for pr in procs if pr.exitcode]
        if bad:
            raise SystemExit(f"[{engine}] worker(s) failed: exit codes {bad}")
    wall = time.perf_counter() - t0
    with open(cache / engine / "_runs.jsonl", "a") as f:
        f.write(json.dumps({"images": len(todo), "wall_seconds": round(wall, 1), "workers": workers,
                            "threads_per_worker": threads, "batch": batch,
                            "finished": datetime.now(UTC).isoformat(timespec="seconds")}) + "\n")
    print(f"[{engine}] {len(todo)} images in {wall / 60:.1f} min ({len(todo) / wall:.2f} img/s)", flush=True)


def run_log(cache: Path, engine: str) -> list[dict]:
    f = cache / engine / "_runs.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.exists() else []


# ---------------------------------------------------------------------------------------------------------------
# Scoring

def label_scores(engine: str, names: list[str], out: np.ndarray, cols: list[str]) -> tuple[pd.DataFrame, dict]:
    """Per-image CXR14 label scores for one engine, plus the mapping table actually used."""
    if engine == "medsiglip":
        s = score_medsiglip(out)
        mapping = {lab: {"outputs": list(pair), "kind": kind} for lab, (pair, kind) in medsiglip_prompts().items()}
        df = pd.DataFrame({lab: s[lab] for lab in LABELS}, index=names)
        df["_all_outputs_max"] = s["_abnormal"]  # the "abnormal vs normal chest x-ray" pair
        return df, mapping
    cmap = XRAYDAR_MAP if engine == "xraydar" else XRV_MAP
    idx = {c: i for i, c in enumerate(cols)}
    df = pd.DataFrame(index=names)
    mapping = {}
    for lab in LABELS:
        outs, kind = cmap[lab]
        df[lab] = out[:, [idx[o] for o in outs]].max(axis=1)
        mapping[lab] = {"outputs": outs, "kind": kind}
    if engine == "xraydar":  # the 37 findings (output 0 is the "not clinically important" meta-class)
        df["_all_outputs_max"] = out[:, 1:].max(axis=1)
    else:
        keep = [i for i, c in enumerate(cols) if c]
        df["_all_outputs_max"] = np.nanmax(out[:, keep], axis=1)
    return df, mapping


def evaluate(df: pd.DataFrame, scores: pd.DataFrame, n_boot: int) -> dict:
    s = scores[~scores.index.duplicated()].loc[df["Image Index"]]
    res = {}
    for lab in LABELS:
        y = df[lab].values
        if y.min() == y.max():
            res[lab] = {"auc": None, "auc_ci": None, "n": int(len(y)), "positives": int(y.sum())}
            continue
        auc, lo, hi = auc_ci(y, s[lab].values, n_boot=n_boot)
        op = at_threshold(y, s[lab].values, 0.5)
        res[lab] = {"auc": round(auc, 4), "auc_ci": [round(lo, 4), round(hi, 4)], "n": int(len(y)),
                    "positives": int(y.sum()),
                    "at_0.5": {"sensitivity": round(op["sensitivity"], 4),
                               "sensitivity_ci": [round(v, 4) for v in op["sensitivity_ci"]],
                               "specificity": round(op["specificity"], 4),
                               "specificity_ci": [round(v, 4) for v in op["specificity_ci"]],
                               "ppv": None if op["ppv"] != op["ppv"] else round(op["ppv"], 4)}}
    res_any = {}
    y = df["any_abnormality"].values
    for key, col in (("max_of_14_label_scores", s[LABELS].max(axis=1).values),
                     ("max_of_all_outputs", s["_all_outputs_max"].values)):
        auc, lo, hi = auc_ci(y, col, n_boot=n_boot)
        res_any[key] = {"auc": round(auc, 4), "auc_ci": [round(lo, 4), round(hi, 4)], "n": int(len(y)),
                        "positives": int(y.sum())}
    aucs = [r["auc"] for r in res.values() if r["auc"] is not None]
    return {"per_finding": res, "mean_auc_14": round(float(np.mean(aucs)), 4) if len(aucs) == len(LABELS) else None,
            "any_abnormality": res_any}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nih-dir", type=Path, required=True)
    ap.add_argument("--images-dir", type=Path, required=True)
    ap.add_argument("--engines", default="xrv_dn121,xrv_rn50,xraydar,medsiglip")
    ap.add_argument("--subset", type=int, default=0, help="stratified subset size (0 = full test split)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--cache-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=HERE / "benchmarks" / "cxr14.json")
    ap.add_argument("--predictions", type=Path, default=None)
    ap.add_argument("--threads", type=int, default=6, help="total CPU threads (workers x threads per worker)")
    ap.add_argument("--n-boot", type=int, default=2000)
    ap.add_argument("--limit", type=int, default=0, help="debug: only the first N selected images")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    import torch

    torch.set_num_threads(args.threads)
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    full = load_test(args.nih_dir, args.images_dir, check_files=not args.report_only)  # scoring needs no images
    df = stratified_subset(full, args.subset, args.seed)
    if args.limit:
        df = df.iloc[: args.limit].reset_index(drop=True)
    print(f"test split {len(full)} images; evaluating {len(df)}", flush=True)

    if not args.report_only:
        for e in engines:
            cfg = ENGINES[e]
            workers = max(1, min(cfg["workers"], args.threads // cfg["threads"]))
            run_engine(e, df, args.cache_dir, cfg["batch"], workers, cfg["threads"])

    summary = {"engines": {}, "mapping": {}, "engines_not_scored": {}}
    preds = df[["Image Index", "Patient ID", "Finding Labels"]].copy()
    for e in engines:
        names, out, cols, secs, n_timed = cached(args.cache_dir, e)
        have = set(names)
        if not set(df["Image Index"]) <= have:
            print(f"[{e}] incomplete ({len(have & set(df['Image Index']))}/{len(df)}): skipped in summary")
            summary["engines_not_scored"][e] = f"run incomplete: {len(have & set(df['Image Index']))}/{len(df)} images"
            continue
        sc, mapping = label_scores(e, names, out, cols)
        r = evaluate(df, sc, args.n_boot)
        r.update({k: v for k, v in ENGINES[e].items() if k not in ("batch", "workers", "threads")})
        runs = run_log(args.cache_dir, e)
        n_run, wall = sum(x["images"] for x in runs), sum(x["wall_seconds"] for x in runs)
        r["timing"] = {
            "seconds_per_image_per_worker": round(secs / max(n_timed, 1), 3),
            "throughput_images_per_second": round(n_run / wall, 3) if wall else None,
            "workers_x_threads": sorted({f"{x['workers']}x{x['threads_per_worker']}" for x in runs}),
            "batch_size": sorted({x["batch"] for x in runs}), "images_timed": n_timed,
            "includes": "PNG decode + preprocessing + forward pass; measured while other jobs shared the VM",
        }
        summary["engines"][e] = r
        summary["mapping"][e] = mapping
        sc = sc[~sc.index.duplicated()]
        for lab in LABELS:
            preds[f"{e}:{lab}"] = sc.loc[df["Image Index"], lab].values
        preds[f"{e}:any_abnormality"] = sc.loc[df["Image Index"], LABELS].max(axis=1).values

    for e in ENGINES:
        if e not in engines and e not in summary["engines_not_scored"]:
            have = set(cached(args.cache_dir, e)[0]) & set(df["Image Index"])
            summary["engines_not_scored"][e] = (f"not scored in this report; {len(have)}/{len(df)} images had been run "
                                                f"when it was written" if have else "not run")

    best = {}
    for lab in LABELS + ["any_abnormality"]:
        get = (lambda r, lab=lab: r["per_finding"][lab]["auc"]) if lab != "any_abnormality" else \
            (lambda r: r["any_abnormality"]["max_of_14_label_scores"]["auc"])
        cand = {e: get(r) for e, r in summary["engines"].items() if get(r) is not None}
        if cand:
            b = max(cand, key=cand.get)
            best[lab] = {"engine": b, "auc": cand[b]}
    summary["best_engine_per_finding"] = best

    prevalence = {lab: int(df[lab].sum()) for lab in LABELS}
    summary.update({
        "benchmark": "NIH ChestX-ray14 official test split, 14-label multi-finding AUC",
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset": {
            "name": "NIH ChestX-ray14 (Data_Entry_2017_v2020.csv, test_list.txt, images from the 12 NIH Box tarballs)",
            "citation": "Wang X, Peng Y, Lu L, Lu Z, Bagheri M, Summers RM. ChestX-ray8: Hospital-scale Chest X-ray "
                        "Database and Benchmarks on Weakly-Supervised Classification and Localization of Common "
                        "Thorax Diseases. IEEE CVPR 2017:2097-2106.",
            "source": "https://nihcc.app.box.com/v/ChestXray-NIHCC (NIH Clinical Center)",
            "official_test_images": int(len(full)), "official_test_patients": int(full["Patient ID"].nunique()),
            "evaluated_images": int(len(df)), "evaluated_patients": int(df["Patient ID"].nunique()),
            "subset": (None if len(df) == len(full) else
                       {"method": "stratified random subset of the official test split; stratum = the image's "
                                  "rarest positive CXR14 label (by test-set prevalence) or No Finding; proportional "
                                  "allocation with largest-remainder rounding",
                        "size": int(len(df)), "seed": args.seed,
                        "reason": "CPU-only VM shared with other jobs, 6 threads: see engines.*.timing. All 25,596 "
                                  "images x 4 engines would take well over a day (X-Raydar and MedSigLIP-448 "
                                  "dominate)."}),
            "positives_per_label": prevalence,
            "any_abnormality_positives": int(df["any_abnormality"].sum()),
        },
        "metric": {"auc": "ROC AUC per label (one-vs-rest, all evaluated images)",
                   "auc_ci": f"95% stratified bootstrap percentile CI, {args.n_boot} resamples, seed 0 "
                             "(training/metrics.auc_ci); image-level resampling, so patients with several images "
                             "make the CI somewhat narrow",
                   "mean_auc_14": "unweighted mean of the 14 per-label AUCs",
                   "at_0.5": "sensitivity / specificity (Wilson 95% CI) and PPV at score 0.5, each engine's native "
                             "cut-off (X-Raydar: official positive threshold; XRV: operating-point-normalised score; "
                             "MedSigLIP: 'present' prompt preferred). Descriptive only: no threshold was fitted on "
                             "this data, and CXR14 prevalence differs from any deployment population.",
                   "any_abnormality": "positive = any CXR14 label (Finding Labels != 'No Finding'). Primary score "
                                      "(pre-specified): max of the engine's 14 mapped label scores. Also reported: "
                                      "max over all of the engine's outputs (X-Raydar: its 37 findings; XRV: its 18 "
                                      "outputs; MedSigLIP: the 'abnormal vs normal chest x-ray' prompt pair).",
                   "best_engine": "highest point AUC; overlapping CIs mean the difference is not established"},
        "environment": {"inference": "GCP VM radai-dev (Intel Xeon 2.8 GHz, AVX-512, no GPU, shared with other "
                                     "jobs: load average ~40 on 16 vCPUs during the run), 6 single-thread workers",
                        "inference_packages": "torch 2.15.0+cpu, torchvision 0.29.2+cpu, torchxrayvision 1.5.7, "
                                              "transformers 5.27.0, scikit-learn 1.9.1, Python 3.12",
                        "report_python": platform.python_version(), "report_torch": torch.__version__},
        "caveats": [
            "CXR14 labels were mined from radiology reports with NLP (estimated >90% label accuracy overall but "
            "noisier for some labels, e.g. Infiltration, Pneumonia, Pleural_Thickening); several studies found many "
            "labels disagree with image review. AUCs measure agreement with these labels, not with ground truth.",
            "TorchXRayVision densenet121-res224-all and resnet50-res512-all were trained on NIH ChestX-ray14 using "
            "XRV's own random patient split, not the official test_list.txt split, so some official test images may "
            "have been training images: their CXR14 AUCs are optimistic and not an external validation.",
            "X-Raydar was trained only on UK NHS data, so CXR14 is an external test set for it. Its label set differs "
            "from CXR14: Infiltration, Mass, Nodule, Pneumonia, Edema, Fibrosis and Pleural_Thickening are scored "
            "with the nearest X-Raydar finding(s) (see mapping, kind = proxy), which disadvantages it on those labels.",
            "MedSigLIP is zero-shot (prompt similarity, no CXR14 training). Its scores depend on prompt wording; "
            "8 of the 14 pairs are benchmark-only prompts that the product does not use.",
            "NIH PNGs are 8-bit, 1024 x 1024, already windowed. X-Raydar's official pipeline starts from DICOM; here "
            "its normalisation and mask-crop run on the PNG pixels (identical output to the official code on the "
            "same pixels).",
            "AUC is threshold-free; no operating point, sensitivity or specificity is claimed here.",
            "Research benchmark only. Not for clinical use.",
        ],
    })
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"wrote {args.out}")
    if args.predictions:
        args.predictions.parent.mkdir(parents=True, exist_ok=True)
        preds.to_csv(args.predictions, index=False)
        print(f"wrote {args.predictions} ({len(preds)} rows)")
    for e, r in summary["engines"].items():
        print(f"{e:10s} mean AUC {r['mean_auc_14']}  any {r['any_abnormality']['max_of_14_label_scores']['auc']}"
              f"  {r['timing']['seconds_per_image_per_worker']} s/img/worker"
              f"  {r['timing']['throughput_images_per_second']} img/s")


if __name__ == "__main__":
    main()
