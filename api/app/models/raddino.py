"""RAD-DINO (microsoft/rad-dino): self-supervised chest X-ray ViT-B/14 image encoder.

Used as the imaging-intelligence backbone: its embeddings feed the CarePlix TB head and can feed any
future downstream classifier. It produces no findings by itself.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
from PIL import Image

from ..config import get_settings
from . import device, local_model_dir


@lru_cache
def model():
    from transformers import AutoImageProcessor, AutoModel

    rid = local_model_dir(get_settings().raddino_id)
    proc = AutoImageProcessor.from_pretrained(rid)
    m = AutoModel.from_pretrained(rid).to(device()).eval()
    return proc, m


def embed(im: Image.Image) -> np.ndarray:
    """1536-d vector: [CLS token (768) | mean of patch tokens (768)]."""
    import torch

    proc, m = model()
    inputs = proc(images=im.convert("RGB"), return_tensors="pt").to(device())
    with torch.inference_mode():
        h = m(**inputs).last_hidden_state[0].float()
    return torch.cat([h[0], h[1:].mean(0)]).cpu().numpy()
