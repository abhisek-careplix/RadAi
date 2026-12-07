"""Download the public NIH/NLM TB chest X-ray sets (Shenzhen + Montgomery) as resized PNGs.

Source: U.S. National Library of Medicine, Lister Hill National Center for Biomedical Communications.
Jaeger S. et al. "Two public chest X-ray datasets for computer-aided screening of pulmonary diseases."
Quant Imaging Med Surg 2014;4(6):475-477. Label is the filename suffix: _0 = normal, _1 = TB.

Images are fetched one by one, downscaled to 1024 px on the long side and stored as 8-bit grayscale PNGs,
so the full set takes ~150 MB instead of ~4.4 GB of zip files.

Usage: python download_data.py --out ../../data/tb
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import io
from pathlib import Path

import httpx
from PIL import Image

BASE = "https://data.lhncbc.nlm.nih.gov/public/Tuberculosis-Chest-X-ray-Datasets"
SETS = {
    "shenzhen": (f"{BASE}/Shenzhen-Hospital-CXR-Set/CXR_png", "CHNCXR_{:04d}_{}.png", 662),
    "montgomery": (f"{BASE}/Montgomery-County-CXR-Set/MontgomerySet/CXR_png", "MCUCXR_{:04d}_{}.png", 400),
}
MAX_SIDE = 1024


async def fetch(client: httpx.AsyncClient, sem: asyncio.Semaphore, url: str) -> bytes | None:
    async with sem:
        for attempt in range(4):
            try:
                r = await client.get(url)
                # The NLM server answers 403 (not 404) for file names that do not exist.
                if r.status_code in (403, 404):
                    return None
                r.raise_for_status()
                return r.content
            except (httpx.HTTPError, httpx.TimeoutException):
                await asyncio.sleep(2 * (attempt + 1))
    print(f"skipped after retries: {url}", flush=True)
    return None


def save_small(data: bytes, dest: Path) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("L")
        w, h = im.size
        im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        im.save(dest, optimize=True)
    return w, h


async def main(out: Path, concurrency: int) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "images").mkdir(exist_ok=True)
    manifest = out / "manifest.csv"
    done = {}
    if manifest.exists():
        with manifest.open() as f:
            done = {r["file"]: r for r in csv.DictReader(f)}
    sem = asyncio.Semaphore(concurrency)
    rows = list(done.values())
    async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:

        async def one(source: str, base: str, name: str, label: int):
            if name in done:
                return
            if (out / "images" / name).exists():  # resumed run: image already saved
                rows.append({"file": name, "source": source, "label": label, "orig_w": "", "orig_h": ""})
                return
            data = await fetch(client, sem, f"{base}/{name}")
            if data is None:
                return
            w, h = await asyncio.to_thread(save_small, data, out / "images" / name)
            rows.append({"file": name, "source": source, "label": label, "orig_w": w, "orig_h": h})

        tasks = []
        for source, (base, pattern, n) in SETS.items():
            for i in range(1, n + 1):
                for label in (0, 1):
                    tasks.append(one(source, base, pattern.format(i, label), label))
        total = len(tasks)
        for k in range(0, total, 64):
            await asyncio.gather(*tasks[k : k + 64])
            print(f"probed {min(k + 64, total)}/{total} · images {len(rows)}", flush=True)

    rows.sort(key=lambda r: r["file"])
    with manifest.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["file", "source", "label", "orig_w", "orig_h"])
        w.writeheader()
        w.writerows(rows)
    tb = sum(int(r["label"]) for r in rows)
    print(f"done: {len(rows)} images ({tb} TB, {len(rows) - tb} normal) -> {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[2] / "data" / "tb")
    ap.add_argument("--concurrency", type=int, default=8)
    a = ap.parse_args()
    asyncio.run(main(a.out, a.concurrency))
