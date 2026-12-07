"""Compute model features for every image in the TB manifest, using the exact code the API runs.

Writes data/tb/features_<engine>.npz (cached; reruns only fill in missing files):
  raddino: 1536-d RAD-DINO embedding
  xrv:     1024-d DenseNet pooled features + 18 operating-point scores (+ score names)
  medsiglip: 1152-d MedSigLIP image embedding + zero-shot "present" preference per prompt (gated model)

Usage: python extract_features.py [--engines raddino,xrv,medsiglip]
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

RADAI = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RADAI / "api"))

from app.models import medsiglip, raddino, xrv  # noqa: E402
sys.path.insert(0, str(RADAI / "training"))
from paths import DATA_DIR  # noqa: E402
from app.models.tb import xrv_score_vector  # noqa: E402

DATA = DATA_DIR / "tb"


def manifest() -> list[dict]:
    with (DATA / "manifest.csv").open() as f:
        return list(csv.DictReader(f))


def run(engine: str, rows: list[dict]) -> None:
    out = DATA / f"features_{engine}.npz"
    have: dict[str, np.ndarray] = {}
    extra: dict[str, np.ndarray] = {}
    if out.exists():
        z = np.load(out, allow_pickle=False)
        have = dict(zip(z["files"].tolist(), z["x"]))
        if "scores" in z:
            extra = dict(zip(z["files"].tolist(), z["scores"]))
    todo = [r for r in rows if r["file"] not in have]
    print(f"{engine}: {len(have)} cached, {len(todo)} to compute", flush=True)
    names = None
    t0 = time.time()
    for i, r in enumerate(todo, 1):
        im = Image.open(DATA / "images" / r["file"]).convert("RGB")
        if engine == "raddino":
            have[r["file"]] = raddino.embed(im)
        elif engine == "xrv":
            o = xrv.run(im, cam_for=0)
            have[r["file"]] = o["features"]
            extra[r["file"]] = xrv_score_vector(o["findings"])
            names = sorted(f["name"] for f in o["findings"])
        elif engine == "medsiglip":
            emb, res = medsiglip.analyze(im)
            res.sort(key=lambda f: f["name"])
            have[r["file"]] = emb
            extra[r["file"]] = np.array([f["score"] for f in res], np.float32)
            names = [f["name"] for f in res]
        if i % 50 == 0 or i == len(todo):
            print(f"  {engine} {i}/{len(todo)} ({(time.time() - t0) / i:.2f}s/img)", flush=True)
    files = [r["file"] for r in rows if r["file"] in have]
    payload = {"files": np.array(files), "x": np.stack([have[f] for f in files])}
    if extra:
        payload["scores"] = np.stack([extra[f] for f in files])
    if names:
        payload["names"] = np.array(names)
    elif out.exists() and "names" in np.load(out):
        payload["names"] = np.load(out)["names"]
    np.savez_compressed(out, **payload)
    print(f"{engine}: wrote {out.name} {payload['x'].shape}", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="raddino,xrv")
    a = ap.parse_args()
    rows = manifest()
    for e in a.engines.split(","):
        run(e.strip(), rows)
