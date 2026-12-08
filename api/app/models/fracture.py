"""Bone X-ray fracture engine: a CarePlix fracture head (image-level score) + open YOLOv8 localiser (boxes).

  head   logistic probe on frozen RAD-DINO and/or MedSigLIP embeddings, trained on FracAtlas by
         training/msk/train.py. Artifacts: $ARTIFACTS_DIR/fracture_head_<variant>.joblib. The variant with the
         best held-out FracAtlas AUC is used (override with FRACTURE_HEAD=<variant>).
  yolo   YOLOv8s from github.com/RuiyangJu/Bone_Fracture_Detection_YOLOv8 (Ju & Cai, Sci Rep 2023), trained on
         GRAZPEDWRI-DX paediatric wrist radiographs. Weights: FRACTURE_YOLO (default
         /models/plain/fracture-yolov8/best.pt). Runs on ultralytics (AGPL-3.0): research testing only.
         It is external for FracAtlas (adult and paediatric, all regions); it only draws boxes here, it never
         sets the fracture score.

`features()` is the single definition of the head input and `detect()` the single YOLO call; training imports
both, so the benchmark and the API cannot drift apart. Models load lazily and are cached for the process.
The caller holds models.GPU_LOCK if it wants serialised inference (this module does not take it).
"""

from __future__ import annotations

import os
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

BACKBONES = {"raddino": ("raddino",), "medsiglip": ("medsiglip",), "concat": ("raddino", "medsiglip")}
YOLO_LABEL = "fracture"
YOLO_DEFAULT = "/models/plain/fracture-yolov8/best.pt"
YOLO_IMGSZ = 640
YOLO_MODEL = "fracture-yolov8s (RuiyangJu/Bone_Fracture_Detection_YOLOv8, GRAZPEDWRI-DX)"
YOLO_LICENCE = (
    "weights: MIT (repo), trained on GRAZPEDWRI-DX (CC BY 4.0); runtime: ultralytics AGPL-3.0, "
    "research testing only"
)
BOX_CONF = 0.25  # ultralytics' default display threshold; FRACTURE_BOX_CONF overrides


class FractureModelMissing(RuntimeError):
    pass


def features(variant: str, emb: dict[str, np.ndarray]) -> np.ndarray:
    """Head input: the backbone embedding(s) for this variant, concatenated in a fixed order."""
    return np.concatenate([np.asarray(emb[b], np.float32).ravel() for b in BACKBONES[variant]])


def embed(backbone: str, im: Image.Image) -> np.ndarray:
    if backbone == "raddino":
        from . import raddino

        return np.asarray(raddino.embed(im), np.float32)
    if backbone == "medsiglip":
        from . import medsiglip

        return np.asarray(medsiglip.embed(im), np.float32)
    raise ValueError(f"unknown backbone {backbone}")


def artifacts_dir() -> Path:
    from ..config import get_settings

    return Path(get_settings().artifacts_dir)  # env ARTIFACTS_DIR


@lru_cache
def artifact(path: Path) -> dict:
    import joblib

    if not path.exists():
        raise FractureModelMissing(f"fracture head not trained yet ({path.name}): run training/msk/train.py")
    return joblib.load(path)


@lru_cache(maxsize=1)
def best_head() -> tuple[str, Path]:
    """(variant, artifact path): FRACTURE_HEAD if set, else the trained head with the best held-out AUC."""
    d = artifacts_dir()
    want = os.getenv("FRACTURE_HEAD", "").strip()
    if want:
        return want, d / f"fracture_head_{want}.joblib"
    found = []
    for p in sorted(d.glob("fracture_head_*.joblib")):
        a = artifact(p)
        auc = a.get("metrics", {}).get("test_auc")
        if a.get("variant") in BACKBONES and isinstance(auc, (int, float)):
            found.append((float(auc), a["variant"], p))
    if not found:
        raise FractureModelMissing(f"no fracture_head_*.joblib in {d}: run training/msk/train.py")
    _, variant, p = max(found)
    return variant, p


def yolo_path() -> str:
    return os.getenv("FRACTURE_YOLO", YOLO_DEFAULT)


@lru_cache
def yolo(path: str):
    if not Path(path).exists():
        raise FractureModelMissing(f"YOLO fracture weights not found at {path} (set FRACTURE_YOLO)")
    from ultralytics import YOLO

    m = YOLO(path, task="detect")
    cls = [k for k, v in m.names.items() if v == YOLO_LABEL]
    if not cls:
        raise FractureModelMissing(f"{path} has no '{YOLO_LABEL}' class: {m.names}")
    return m, cls[0]


def _yolo_device():
    from . import device

    d = device()
    return 0 if d == "cuda" else d


def detect(im: Image.Image, conf: float = BOX_CONF) -> list[dict]:
    """YOLO fracture boxes in original pixels, highest score first."""
    m, cls = yolo(yolo_path())
    r = m.predict(
        im.convert("RGB"), conf=conf, imgsz=YOLO_IMGSZ, classes=[cls], device=_yolo_device(), verbose=False
    )[0]
    xyxy = r.boxes.xyxy.cpu().numpy() if len(r.boxes) else np.zeros((0, 4))
    sc = r.boxes.conf.cpu().numpy() if len(r.boxes) else np.zeros(0)
    out = [
        {"box": [round(float(v), 1) for v in b], "score": float(s), "label": YOLO_LABEL}
        for b, s in zip(xyxy, sc)
    ]
    return sorted(out, key=lambda d: d["score"], reverse=True)


def run(
    im: Image.Image, emb: dict[str, np.ndarray] | None = None, operating_point: str | None = None
) -> dict:
    """Fracture score from the best head + YOLO boxes. `emb` may carry embeddings the caller already computed
    ({"raddino": 1536-d, "medsiglip": 1152-d}, from the unmodified image). A model that fails is reported in
    `models` with its error and contributes nothing: no score or box is ever filled in from another model."""
    op = operating_point or os.getenv("FRACTURE_OPERATING_POINT", "standard")
    out: dict = {
        "fracture": {"score": None, "threshold": None, "flag": None, "model": None, "version": None},
        "boxes": [],
        "models": {},
    }

    t = time.perf_counter()
    try:
        variant, path = best_head()
        a = artifact(path)
        e = dict(emb or {})
        for b in BACKBONES[variant]:
            if b not in e:
                e[b] = embed(b, im)
        p = float(a["pipeline"].predict_proba(features(variant, e)[None, :])[0, 1])
        thr = float(a.get("thresholds", {}).get(op, a["threshold"]))
        out["fracture"] = {
            "score": p,
            "threshold": thr,
            "flag": p >= thr,
            "model": f"fracture-head-{variant}",
            "version": a.get("version", ""),
            "operating_point": op,
        }
        out["models"]["fracture_head"] = {
            "ok": True,
            "variant": variant,
            "backbone": a.get("backbone", ""),
            "version": a.get("version", ""),
            "metrics": a.get("metrics", {}),
            "trained_on": a.get("trained_on", ""),
            "ms": round((time.perf_counter() - t) * 1000),
        }
    except Exception as ex:  # noqa: BLE001 - reported per model, never fatal
        out["models"]["fracture_head"] = {
            "ok": False,
            "error": f"{type(ex).__name__}: {ex}",
            "ms": round((time.perf_counter() - t) * 1000),
        }

    t = time.perf_counter()
    try:
        box_conf = float(os.getenv("FRACTURE_BOX_CONF", BOX_CONF))
        dets = detect(im, conf=min(box_conf, 0.001))
        out["boxes"] = [d for d in dets if d["score"] >= box_conf]
        out["models"]["fracture_yolo"] = {
            "ok": True,
            "model": YOLO_MODEL,
            "weights": yolo_path(),
            "licence": YOLO_LICENCE,
            "image_score": max((d["score"] for d in dets), default=0.0),
            "box_threshold": box_conf,
            "note": "external model (paediatric wrist training data): boxes only, not the fracture score",
            "ms": round((time.perf_counter() - t) * 1000),
        }
    except Exception as ex:  # noqa: BLE001
        out["models"]["fracture_yolo"] = {
            "ok": False,
            "error": f"{type(ex).__name__}: {ex}",
            "ms": round((time.perf_counter() - t) * 1000),
        }
    return out
