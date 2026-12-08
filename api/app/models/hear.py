"""Google HeAR (Health Acoustic Representations): 512-d embeddings of 2 s health sounds (coughs, breaths).

ViT-L masked autoencoder trained on ~174k hours of health audio. Used here as the frozen backbone for the
CarePlix cough heads. Gated model (HAI-DEF terms): accept them for google/hear-pytorch on Hugging Face first.
Each clip is preprocessed on its own: HeAR's preprocessing min-max scales the whole batch, so batching clips
before preprocessing would make one cough's embedding depend on its neighbours.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from ..config import get_settings
from . import device, local_model_dir


@lru_cache
def model():
    from transformers import AutoModel

    return AutoModel.from_pretrained(local_model_dir(get_settings().hear_id)).to(device()).eval()


def embed(clips: np.ndarray, batch: int = 16) -> np.ndarray:
    """[n, 32000] float32 16 kHz clips -> [n, 512] embeddings."""
    import torch

    from .hear_audio import preprocess_audio

    m = model()
    out = []
    for i in range(0, len(clips), batch):
        specs = torch.cat([preprocess_audio(torch.from_numpy(np.ascontiguousarray(c[None, :32000], np.float32)))
                           for c in clips[i: i + batch]])
        with torch.inference_mode():
            o = m(specs.to(device()), return_dict=True)
        e = getattr(o, "pooler_output", None)
        if e is None:
            e = o.last_hidden_state[:, 0]
        out.append(e.float().cpu().numpy())
    return np.concatenate(out) if out else np.zeros((0, 512), np.float32)
