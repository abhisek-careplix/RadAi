"""Download FracAtlas and build the fracture manifest.

Source: Abedeen I. et al. "FracAtlas: A Dataset for Fracture Classification, Localization and Segmentation of
Musculoskeletal Radiographs." Scientific Data 10, 521 (2023). doi:10.1038/s41597-023-02432-4
Data: figshare doi:10.6084/m9.figshare.22363012 (version 7, FracAtlas.zip, 338 MB), licence CC BY 4.0.
4,083 radiographs (hand, leg, hip, shoulder; some show several regions) from three hospitals in Bangladesh,
719 fractured in version 7 (the paper reports 717), with fracture boxes (YOLO / VOC / COCO).

Writes into --out (default $RADAI_DATA_DIR/fracatlas):
  FracAtlas.zip                 the figshare archive (MD5-checked, reused on rerun)
  raw/FracAtlas/...             the extracted archive (images stay as published JPEGs)
  manifest.csv                  one row per image: file (relative to raw/FracAtlas/images), fractured, body_part,
                                region flags, hardware, multiscan, views, fracture_count, width, height, n_boxes
  boxes.json                    {image_id: [[x0, y0, x1, y1], ...]} fracture boxes in original pixels

body_part is the single region flagged in dataset.csv (hand / leg / hip / shoulder), or "mixed" when the image is
flagged mixed or shows several regions. FracAtlas publishes no patient identifier, so images of the same patient
cannot be grouped (see the near-duplicate check in train.py).

Usage: python -I download_fracatlas.py [--out DIR]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import zipfile
from pathlib import Path

import httpx
from PIL import Image

URL = "https://ndownloader.figshare.com/files/65518038"  # figshare redirects to a 10-second signed URL
MD5 = "fe9da2c7c285915ebee69dfdab8fd396"
SIZE = 338_436_460
REGIONS = ("hand", "leg", "hip", "shoulder")
FLAGS = ("hardware", "multiscan", "frontal", "lateral", "oblique")


def md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(dest: Path) -> None:
    if dest.exists() and dest.stat().st_size == SIZE and md5(dest) == MD5:
        print(f"have {dest.name} (MD5 ok)")
        return
    tmp = dest.with_suffix(".part")
    for attempt in range(4):
        try:
            with httpx.stream("GET", URL, follow_redirects=True, timeout=120) as r:
                r.raise_for_status()
                with tmp.open("wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        f.write(chunk)
            break
        except httpx.HTTPError as e:
            print(f"download attempt {attempt + 1} failed: {e}")
    got = md5(tmp)
    if got != MD5:
        raise SystemExit(f"MD5 mismatch for FracAtlas.zip: {got} != {MD5}")
    os.replace(tmp, dest)
    print(f"downloaded {dest.name} ({dest.stat().st_size / 1e6:.0f} MB, MD5 ok)")


def extract(zpath: Path, raw: Path) -> Path:
    root = raw / "FracAtlas"
    if (root / "dataset.csv").exists():
        return root
    raw.mkdir(parents=True, exist_ok=True)
    base = raw.resolve()
    with zipfile.ZipFile(zpath) as z:
        for m in z.infolist():
            target = (raw / m.filename).resolve()
            if base not in target.parents and target != base:
                raise SystemExit(f"unsafe path in archive: {m.filename}")
        z.extractall(raw)
    return root


def body_part(r: dict) -> str:
    on = [p for p in REGIONS if r[p] == "1"]
    if r["mixed"] == "1" or len(on) != 1:
        return "mixed"
    return on[0]


def yolo_boxes(path: Path, w: int, h: int) -> list[list[float]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        p = line.split()
        if len(p) < 5:
            continue
        cx, cy, bw, bh = (float(v) for v in p[1:5])
        out.append(
            [
                round((cx - bw / 2) * w, 1),
                round((cy - bh / 2) * h, 1),
                round((cx + bw / 2) * w, 1),
                round((cy + bh / 2) * h, 1),
            ]
        )
    return out


def build(root: Path, out: Path) -> None:
    with (root / "dataset.csv").open() as f:
        rows = list(csv.DictReader(f))
    images = root / "images"
    manifest, boxes, moved = [], {}, 0
    for r in rows:
        iid, frac = r["image_id"], int(r["fractured"])
        # The label in dataset.csv is the reference; 2 images in v7 also have a copy in the other folder.
        folder = "Fractured" if frac else "Non_fractured"
        if not (images / folder / iid).exists():
            folder = "Non_fractured" if frac else "Fractured"
            moved += 1
        with Image.open(images / folder / iid) as im:
            w, h = im.size
        b = yolo_boxes(root / "Annotations" / "YOLO" / f"{Path(iid).stem}.txt", w, h)
        if b:
            boxes[iid] = b
        manifest.append(
            {
                "file": f"{folder}/{iid}",
                "image_id": iid,
                "fractured": frac,
                "body_part": body_part(r),
                **{p: int(r[p]) for p in (*REGIONS, "mixed", *FLAGS)},
                "fracture_count": int(r["fracture_count"] or 0),
                "width": w,
                "height": h,
                "n_boxes": len(b),
            }
        )
    with (out / "manifest.csv").open("w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=list(manifest[0]))
        wr.writeheader()
        wr.writerows(manifest)
    (out / "boxes.json").write_text(json.dumps(boxes))
    n_pos = sum(m["fractured"] for m in manifest)
    parts: dict[str, list[int]] = {}
    for m in manifest:
        parts.setdefault(m["body_part"], [0, 0])[m["fractured"]] += 1
    print(
        f"manifest: {len(manifest)} images, {n_pos} fractured, {sum(map(len, boxes.values()))} boxes"
        f" ({moved} image(s) found only in the other folder)"
    )
    for p, (neg, pos) in sorted(parts.items()):
        print(f"  {p:9s} {neg + pos:5d} images, {pos:4d} fractured")


def main() -> None:
    ap = argparse.ArgumentParser()
    default = Path(os.getenv("RADAI_DATA_DIR", Path(__file__).resolve().parents[2] / "data")) / "fracatlas"
    ap.add_argument("--out", type=Path, default=default)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    download(a.out / "FracAtlas.zip")
    root = extract(a.out / "FracAtlas.zip", a.out / "raw")
    build(root, a.out)


if __name__ == "__main__":
    main()
