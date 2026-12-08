"""Compute model outputs for every FracAtlas image, using the exact code the API runs.

Writes into $RADAI_DATA_DIR/fracatlas (cached; reruns only fill in missing images):
  features_raddino.npz     1536-d RAD-DINO embedding   (api/app/models/raddino.py: CLS | mean patch token)
  features_medsiglip.npz   1152-d MedSigLIP embedding  (api/app/models/medsiglip.py: L2-normalised)
  yolo_detections.json     YOLO localiser (api/app/models/fracture.py detect(), conf >= 0.001): per image the
                           max fracture-box confidence (image-level score) and the top 20 boxes
Images go in as published (no extra preprocessing), so the API can reuse the embeddings it already computes.
Seconds per image and the torch thread count are stored with each result (timing goes into the benchmark).

On a shared CPU machine several single-threaded shards are much faster than one multi-threaded process:
  OMP_NUM_THREADS=1 python extract_features.py --engines medsiglip --shard 0/3   (and 1/3, 2/3 side by side)
  python extract_features.py --engines medsiglip                                 (merge the shards)
Each shard writes <name>.shard<i>of<n>.<ext>; a run without --shard merges every shard file into the main
file, computes anything still missing, and removes the shard files.

Model folders: RADDINO_ID / MEDSIGLIP_ID (local copies; MedSigLIP is gated on Hugging Face) and FRACTURE_YOLO.
Usage: python extract_features.py [--engines raddino,medsiglip,yolo] [--shard I/N] [--limit N]
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageFile

# A few FracAtlas JPEGs are cut short by a few bytes (e.g. "22 bytes not processed"); PIL then refuses to decode
# them. Decode what is there instead: the missing bytes are the last few pixel rows at most.
ImageFile.LOAD_TRUNCATED_IMAGES = True

RADAI = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RADAI / "api"))
sys.path.insert(0, str(RADAI / "training"))
from paths import DATA_DIR  # noqa: E402

DATA = DATA_DIR / "fracatlas"
IMAGES = DATA / "raw" / "FracAtlas" / "images"
YOLO_TOP = 20
LEGACY_THREADS = {"raddino": 6, "medsiglip": 6, "yolo": 1}  # results saved before threads were recorded


def manifest() -> list[dict]:
    with (DATA / "manifest.csv").open() as f:
        return list(csv.DictReader(f))


def path(engine: str, shard: tuple[int, int] | None = None) -> Path:
    base, ext = ("yolo_detections", ".json") if engine == "yolo" else (f"features_{engine}", ".npz")
    return DATA / f"{base}{f'.shard{shard[0]}of{shard[1]}' if shard else ''}{ext}"


def shard_files(engine: str) -> list[Path]:
    main = path(engine)
    return sorted(DATA.glob(f"{main.stem}.shard*of*{main.suffix}"))


def read(engine: str, p: Path) -> dict[str, dict]:
    if engine == "yolo":
        recs = json.loads(p.read_text())
        for r in recs.values():
            r.setdefault("threads", LEGACY_THREADS[engine])
        return recs
    z = np.load(p, allow_pickle=False)
    files = z["files"].tolist()
    secs = z["seconds"] if "seconds" in z else np.full(len(files), np.nan)
    thr = z["threads"] if "threads" in z else np.full(len(files), LEGACY_THREADS[engine])
    return {f: {"x": x, "seconds": float(s), "threads": int(t)} for f, x, s, t in zip(files, z["x"], secs, thr)}


def write(engine: str, p: Path, recs: dict[str, dict], order: list[str]) -> None:
    files = [f for f in order if f in recs]
    if not files:
        return
    tmp = p.with_name(p.stem + ".tmp" + p.suffix)
    if engine == "yolo":
        tmp.write_text(json.dumps({f: recs[f] for f in files}))
    else:
        np.savez_compressed(
            tmp,
            files=np.array(files),
            x=np.stack([recs[f]["x"] for f in files]),
            seconds=np.array([recs[f]["seconds"] for f in files], np.float32),
            threads=np.array([recs[f]["threads"] for f in files], np.int16),
        )
    os.replace(tmp, p)


def computer(engine: str):
    """image -> result record, through the API's own model code."""
    if engine == "yolo":
        from app.models.fracture import detect

        def f(im):
            dets = detect(im, conf=0.001)
            return {
                "score": max((d["score"] for d in dets), default=0.0),
                "boxes": [[*d["box"], round(d["score"], 5)] for d in dets[:YOLO_TOP]],
            }

        return f
    if engine == "raddino":
        from app.models.raddino import embed
    elif engine == "medsiglip":
        from app.models.medsiglip import embed
    else:
        raise SystemExit(f"unknown engine {engine}")
    return lambda im: {"x": np.asarray(embed(im), np.float32)}


def run(engine: str, rows: list[dict], shard: tuple[int, int] | None, every: int = 100) -> None:
    import torch

    fn = computer(engine)
    threads = int(os.getenv("OMP_NUM_THREADS", "6"))
    torch.set_num_threads(threads)  # after imports (ultralytics) that may touch it
    have: dict[str, dict] = {}
    main = path(engine)
    for p in ([main] if main.exists() else []) + shard_files(engine):
        have.update(read(engine, p))
    mine = rows if shard is None else [r for k, r in enumerate(rows) if k % shard[1] == shard[0]]
    # the main file keeps every cached image in manifest order (also under --limit); a shard keeps its own
    order = [r["file"] for r in (manifest() if shard is None else mine)]
    todo = [r for r in mine if r["file"] not in have]
    out = path(engine, shard)
    tag = f"{engine}{f' shard {shard[0]}/{shard[1]}' if shard else ''}"
    print(f"{tag}: {len(mine) - len(todo)} cached, {len(todo)} to compute, {threads} thread(s)", flush=True)
    if todo:  # load the model outside the timed loop
        with Image.open(IMAGES / todo[0]["file"]) as im:
            fn(im.convert("RGB"))
    t0 = time.time()
    for i, r in enumerate(todo, 1):
        with Image.open(IMAGES / r["file"]) as im:
            im = im.convert("RGB")
            t = time.perf_counter()
            rec = fn(im)
            rec.update(seconds=round(time.perf_counter() - t, 4), threads=threads)
        have[r["file"]] = rec
        if i % every == 0 or i == len(todo):
            print(f"  {tag} {i}/{len(todo)} ({(time.time() - t0) / i:.2f}s/img)", flush=True)
            write(engine, out, have, order)  # checkpoint: a stopped run resumes from here
    write(engine, out, have, order)
    if shard is None:
        for p in shard_files(engine):
            p.unlink()
    print(f"{tag}: wrote {out.name} ({sum(f in have for f in order)} images)", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="raddino,medsiglip,yolo")
    ap.add_argument("--shard", default="", help="I/N: only manifest rows with index %% N == I")
    ap.add_argument("--limit", type=int, default=0, help="only the first N manifest rows (smoke test)")
    a = ap.parse_args()
    rows = manifest()
    if a.limit:
        rows = rows[: a.limit]
    sh = tuple(int(v) for v in a.shard.split("/")) if a.shard else None
    for e in a.engines.split(","):
        run(e.strip(), rows, sh)
