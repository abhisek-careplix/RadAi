"""Heatmaps, overlay images and region boxes from a coarse saliency grid.

`crop` is (x0, y0, w, h) in source pixels: the part of the image the model actually saw.
"""
from __future__ import annotations

import numpy as np
from PIL import Image


def _heat(cam: np.ndarray, w: int, h: int) -> np.ndarray:
    cam = np.clip(cam / (cam.max() + 1e-8), 0, 1)
    return np.asarray(Image.fromarray((cam * 255).astype(np.uint8), "L").resize((w, h), Image.BILINEAR),
                      dtype=np.float32) / 255.0


def heatmap_png(cam: np.ndarray, crop, size) -> Image.Image:
    """Transparent RGBA heatmap at source size, for overlaying in the browser viewer."""
    from matplotlib import colormaps

    x0, y0, w, h = crop
    heat = _heat(cam, w, h)
    rgba = (colormaps["inferno"](heat) * 255).astype(np.uint8)
    rgba[..., 3] = (heat ** 1.5 * 200).astype(np.uint8)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.paste(Image.fromarray(rgba, "RGBA"), (x0, y0))
    return layer


def overlay(im: Image.Image, cam: np.ndarray, crop) -> Image.Image:
    """Heatmap blended onto the image (stored back in the PACS as a Secondary Capture)."""
    from matplotlib import colormaps

    x0, y0, w, h = crop
    heat = _heat(cam, w, h)
    rgba = (colormaps["inferno"](heat) * 255).astype(np.uint8)
    rgba[..., 3] = (heat ** 1.5 * 0.55 * 255).astype(np.uint8)
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    layer.paste(Image.fromarray(rgba, "RGBA"), (x0, y0))
    return Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")


def regions(cam: np.ndarray, crop, size, label: str, thresh: float = 0.6, max_regions: int = 2) -> list[dict]:
    """Normalised [x, y, w, h] boxes around the hottest blobs, with a lung-zone description."""
    from skimage.measure import label as cc_label, regionprops

    x0, y0, w, h = crop
    W, H = size
    grid = 112
    up = _heat(cam, grid, grid)
    props = sorted(regionprops(cc_label(up >= thresh), intensity_image=up), key=lambda p: -p.intensity_max)
    out = []
    for p in props[:max_regions]:
        r0, c0, r1, c1 = p.bbox
        bx, by = (x0 + c0 * w / grid) / W, (y0 + r0 * h / grid) / H
        bw, bh = (c1 - c0) * w / grid / W, (r1 - r0) * h / grid / H
        out.append({"box": [round(bx, 4), round(by, 4), round(bw, 4), round(bh, 4)], "label": label,
                    "kind": "saliency", "zone": zone(bx + bw / 2, by + bh / 2)})
    return out


def zone(cx: float, cy: float) -> str:
    """Rough lung zone for a normalised centre point, assuming a standard PA/AP frontal view
    (image left = patient's right)."""
    side = "right" if cx < 0.5 else "left"
    level = "upper" if cy < 0.4 else "middle" if cy < 0.6 else "lower"
    return f"{side} {level} zone"
