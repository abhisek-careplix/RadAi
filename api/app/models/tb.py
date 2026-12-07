"""CarePlix TB heads: linear probes on frozen backbones, trained by training/tb/train.py.

Each variant is a separate registry model (tb-head-medsiglip / -raddino / -xrv) with its own gates.
`saliency()` back-propagates the head's TB logit through the backbone to the patch tokens, giving a
TB-specific attention map (Grad-CAM over ViT tokens). It shows the model's evidence, not a lesion outline.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

from . import device


class TBHeadMissing(RuntimeError):
    pass


@lru_cache
def artifact(path: Path) -> dict:
    import joblib

    if not path.exists():
        raise TBHeadMissing(f"TB head not trained yet ({path.name}): run `make tb-train`")
    return joblib.load(path)


def xrv_score_vector(findings: list[dict]) -> np.ndarray:
    """TorchXRayVision scores in a fixed (alphabetical) order."""
    return np.array([f["score"] for f in sorted(findings, key=lambda f: f["name"])], np.float32)


def predict(path: Path, x: np.ndarray, operating_point: str = "standard") -> dict:
    a = artifact(path)
    p = float(a["pipeline"].predict_proba(x[None, :].astype(np.float32))[0, 1])
    thr = float(a.get("thresholds", {}).get(operating_point, a["threshold"]))
    return {"score": p, "threshold": thr, "operating_point": operating_point, "flag": p >= thr,
            "metrics": a.get("metrics", {}), "trained_on": a.get("trained_on", ""),
            "version": a.get("version", ""), "variant": a.get("variant", ""), "backbone": a.get("backbone", "")}


def _linear(path: Path):
    """(coef, intercept) of the standardised logistic head as torch-friendly arrays."""
    pipe = artifact(path)["pipeline"]
    scaler, lr = pipe.steps[0][1], pipe.steps[-1][1]
    w = lr.coef_[0] / scaler.scale_
    b = lr.intercept_[0] - float(np.dot(lr.coef_[0], scaler.mean_ / scaler.scale_))
    return w.astype(np.float32), float(b)


def _token_cam(tokens, grad, n_prefix: int) -> np.ndarray:
    import torch

    t, g = tokens[0, n_prefix:], grad[0, n_prefix:]
    cam = torch.relu((t * g).sum(-1)).detach().float().cpu().numpy()
    side = int(round(len(cam) ** 0.5))
    return cam[: side * side].reshape(side, side)


def saliency(path: Path, variant: str, im: Image.Image) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """(token grid heatmap, crop box in source pixels) for the TB logit of this head."""
    import torch

    w, b = _linear(path)
    W = torch.from_numpy(w).to(device())
    rgb = im.convert("RGB")
    if variant == "raddino":
        from . import raddino

        proc, m = raddino.model()
        inputs = proc(images=rgb, return_tensors="pt").to(device())
        with torch.enable_grad():
            h = m(**inputs).last_hidden_state
            h.retain_grad()
            f = torch.cat([h[0, 0], h[0, 1:].mean(0)])
            (f @ W + b).backward()
        side = min(im.size)  # processor: shortest side resize + centre crop == central square
        crop = ((im.width - side) // 2, (im.height - side) // 2, side, side)
        return _token_cam(h, h.grad, 1), crop
    if variant == "medsiglip":
        from . import medsiglip

        proc, m, _ = medsiglip.model()
        inputs = proc(images=[rgb], return_tensors="pt").to(device())
        with torch.enable_grad():
            out = m.vision_model(pixel_values=inputs["pixel_values"])
            h = out.last_hidden_state
            h.retain_grad()
            v = out.pooler_output[0]
            v = v / v.norm()
            (v @ W + b).backward()
        return _token_cam(h, h.grad, 0), (0, 0, im.width, im.height)  # processor resizes the full image
    raise ValueError(f"no saliency for variant {variant}")
