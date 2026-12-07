"""TorchXRayVision DenseNet-121 (densenet121-res224-all): 18 chest X-ray findings + Grad-CAM attention.

Scores use XRV's operating-point normalisation, so 0.5 sits at each head's default operating point from
the original training data. They are not calibrated probabilities for any new population.
Grad-CAM shows where the network looked for a finding. It is a saliency map, not a lesion detector.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
from PIL import Image

from ..config import get_settings
from . import device

# Findings worth surfacing first in a chest X-ray triage view (others are still returned).
PRIORITY = {"Consolidation", "Lung Opacity", "Effusion", "Pneumothorax", "Cardiomegaly", "Mass",
            "Nodule", "Infiltration", "Pneumonia", "Atelectasis", "Edema", "Fibrosis"}


@lru_cache
def model():
    import torchxrayvision as xrv

    return xrv.models.DenseNet(weights=get_settings().xrv_weights).to(device()).eval()


def preprocess(im: Image.Image) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """XRV preprocessing. Returns (1x224x224 array, crop box (x, y, side, side) in source pixels)."""
    import torchxrayvision as xrv

    a = np.asarray(im.convert("L"), dtype=np.float32)
    h, w = a.shape
    side = min(h, w)
    x0, y0 = (w - side) // 2, (h - side) // 2
    a = xrv.datasets.normalize(a, 255)[None, ...]
    a = xrv.datasets.XRayCenterCrop()(a)
    a = xrv.datasets.XRayResizer(224, engine="cv2" if _has_cv2() else "skimage")(a)
    return a, (x0, y0, side, side)


@lru_cache
def _has_cv2() -> bool:
    try:
        import cv2  # noqa: F401

        return True
    except ImportError:
        return False


def run(im: Image.Image, cam_for: int = 2) -> dict:
    """Scores for every pathology, the 1024-d pooled features (for the TB head) and Grad-CAM maps."""
    import torch
    import torch.nn.functional as F

    m = model()
    a, crop = preprocess(im)
    x = torch.from_numpy(a).float().unsqueeze(0).to(device())

    acts = {}
    hook = m.features.register_forward_hook(lambda _m, _i, o: acts.__setitem__("f", o))
    try:
        with torch.enable_grad():
            x.requires_grad_(False)
            out = m(x)
            fmap = acts["f"]
            fmap.retain_grad()
            scores = out[0].detach().float().cpu().numpy()
            names = list(m.pathologies)
            rows = [
                {"name": n, "score": float(s), "source": "TorchXRayVision"}
                for n, s in zip(names, scores)
                if n and np.isfinite(s)
            ]
            rows.sort(key=lambda r: r["score"], reverse=True)

            # Grad-CAM for the top-scoring priority findings above the operating point.
            targets = [r for r in rows if r["name"] in PRIORITY and r["score"] >= 0.5][:cam_for]
            cams = []
            for t in targets:
                m.zero_grad(set_to_none=True)
                fmap.grad = None
                out[0, names.index(t["name"])].backward(retain_graph=True)
                g = fmap.grad[0]  # C x 7 x 7
                w = g.mean(dim=(1, 2), keepdim=True)
                cam = F.relu((w * fmap[0]).sum(0)).detach()
                cam = cam / (cam.max() + 1e-8)
                cams.append({"finding": t["name"], "score": t["score"], "cam": cam.float().cpu().numpy()})
            pooled = F.adaptive_avg_pool2d(F.relu(fmap.detach()), 1).flatten().float().cpu().numpy()
    finally:
        hook.remove()

    return {"findings": rows, "features": pooled, "cams": cams, "crop": crop, "size": im.size}


def cam_regions(cam: np.ndarray, crop: tuple[int, int, int, int], size: tuple[int, int], label: str,
                thresh: float = 0.6, max_regions: int = 2) -> list[dict]:
    """Bounding boxes (normalised x, y, w, h of the full image) around the hottest Grad-CAM blobs."""
    from skimage.measure import label as cc_label, regionprops
    from skimage.transform import resize

    x0, y0, side, _ = crop
    W, H = size
    up = resize(cam, (224, 224), order=1)
    props = sorted(regionprops(cc_label(up >= thresh), intensity_image=up), key=lambda p: -p.intensity_max)
    regions = []
    for p in props[:max_regions]:
        r0, c0, r1, c1 = p.bbox
        s = side / 224
        bx, by = (x0 + c0 * s) / W, (y0 + r0 * s) / H
        bw, bh = (c1 - c0) * s / W, (r1 - r0) * s / H
        regions.append({"box": [round(bx, 4), round(by, 4), round(bw, 4), round(bh, 4)],
                        "label": f"Model attention · {label}", "kind": "saliency"})
    return regions


def heatmap_overlay(im: Image.Image, cam: np.ndarray, crop: tuple[int, int, int, int]) -> Image.Image:
    """Blend a Grad-CAM map onto the image (for the PACS write-back and the UI heatmap)."""
    from matplotlib import colormaps

    x0, y0, side, _ = crop
    base = im.convert("RGB")
    heat = Image.fromarray((cam * 255).astype(np.uint8), "L").resize((side, side), Image.BILINEAR)
    rgba = (colormaps["inferno"](np.asarray(heat) / 255.0) * 255).astype(np.uint8)
    alpha = (np.asarray(heat, dtype=np.float32) / 255.0) ** 1.5 * 0.55
    rgba[..., 3] = (alpha * 255).astype(np.uint8)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    layer.paste(Image.fromarray(rgba, "RGBA"), (x0, y0))
    return Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")


def heatmap_png(cam: np.ndarray, crop: tuple[int, int, int, int], size: tuple[int, int]) -> Image.Image:
    """Transparent RGBA heatmap at the source image size, for overlaying in the browser viewer."""
    from matplotlib import colormaps

    x0, y0, side, _ = crop
    heat = Image.fromarray((cam * 255).astype(np.uint8), "L").resize((side, side), Image.BILINEAR)
    rgba = (colormaps["inferno"](np.asarray(heat) / 255.0) * 255).astype(np.uint8)
    rgba[..., 3] = ((np.asarray(heat, dtype=np.float32) / 255.0) ** 1.5 * 200).astype(np.uint8)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.paste(Image.fromarray(rgba, "RGBA"), (x0, y0))
    return layer
