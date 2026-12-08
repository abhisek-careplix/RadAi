"""HeAR embeddings for the CODA solicited coughs -> $RADAI_DATA_DIR/cough/hear_coda.npz

Each ~0.5 s cough fragment goes through exactly the screening-time path (app.audio.pad_fragment ->
app.models.hear.embed), so the trained heads see the same input in training and in the field.

    python training/cough/extract_hear.py [--max-per-person 30]
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / "api"))
from paths import DATA_DIR  # noqa: E402

CODA = DATA_DIR / "cough" / "coda"
OUT = DATA_DIR / "cough" / "hear_coda.npz"
SEED = 20261208


def tables() -> tuple[Path, Path]:
    """(clinical table with the TB label, table linking participants to cough files), found by their columns."""
    clinical = sounds = None
    for p in sorted(CODA.rglob("*.csv")):
        with p.open(newline="") as f:
            cols = {c.strip().lower() for c in next(csv.reader(f), [])}
        if "tb_status" in cols and clinical is None:
            clinical = p
        if "filename" in cols and "participant" in cols and sounds is None:
            sounds = p
    if not clinical or not sounds:
        sys.exit(f"Could not find the CODA metadata tables under {CODA} (run download_coda.py; check column names)")
    return clinical, sounds


def load_wav(path: Path) -> np.ndarray:
    from math import gcd

    from scipy.io import wavfile
    from scipy.signal import resample_poly

    sr, raw = wavfile.read(path)
    x = raw.astype(np.float32)
    if np.issubdtype(raw.dtype, np.integer):  # PCM -> [-1, 1]
        x = x / float(np.iinfo(raw.dtype).max + 1)
    if x.ndim > 1:
        x = x.mean(1)
    if sr != 16000:
        g = gcd(int(sr), 16000)
        x = resample_poly(x, 16000 // g, int(sr) // g).astype(np.float32)
    return x


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-per-person", type=int, default=30)
    a = ap.parse_args()
    from app import audio
    from app.models import hear

    clinical, sounds = tables()
    wavs = {p.name: p for p in CODA.rglob("*.wav")}
    by_person: dict[str, list[Path]] = defaultdict(list)
    with sounds.open(newline="") as f:
        for r in csv.DictReader(f):
            r = {k.strip().lower(): v for k, v in r.items()}
            fn = Path(r["filename"]).name
            if fn in wavs:
                by_person[r["participant"]].append(wavs[fn])
    rng = np.random.default_rng(SEED)
    people, files = [], []
    for pid in sorted(by_person):
        fs = sorted(by_person[pid])
        if len(fs) > a.max_per_person:
            fs = [fs[i] for i in sorted(rng.choice(len(fs), a.max_per_person, replace=False))]
        people += [pid] * len(fs)
        files += fs
    print(f"{len(by_person)} participants, {len(files)} coughs (max {a.max_per_person} each); "
          f"clinical table {clinical.name}, sound table {sounds.name}", flush=True)
    embs, t0 = [], time.monotonic()
    for i in range(0, len(files), 64):
        clips = np.stack([audio.pad_fragment(load_wav(p)) for p in files[i: i + 64]])
        embs.append(hear.embed(clips))
        done = i + len(clips)
        if done % 1024 < 64:
            print(f"  {done}/{len(files)} ({(time.monotonic() - t0) / done:.3f}s/cough)", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT, participant=np.array(people), cough_file=np.array([p.name for p in files]),
                        emb=np.concatenate(embs).astype(np.float32), clinical_table=str(clinical))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
