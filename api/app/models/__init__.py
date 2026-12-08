"""Model engines. Each loads lazily on first use and is cached for the life of the process."""
from __future__ import annotations

import threading
from functools import lru_cache

from ..config import get_settings

GPU_LOCK = threading.Lock()  # one inference at a time: keeps peak GPU/unified memory bounded


def local_model_dir(path: str) -> str:
    """Model folders on the Cloud Storage mount (/models/...) are copied once to local memory (/tmp) before loading.

    Loading straight from the gcsfuse mount memory-maps the weights over the network, so every forward pass
    re-reads them from the bucket (measured: 20 s per image instead of about 1 s). Hub ids and local paths pass
    through unchanged.
    """
    import os
    import shutil

    if not path.startswith("/models/") or not os.path.isdir(path):
        return path
    dest = os.path.join("/tmp/models", os.path.relpath(path, "/models"))
    marker = os.path.join(dest, ".complete")
    if not os.path.exists(marker):
        tmp = dest + ".partial"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(path, tmp)
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(tmp, dest)
        open(marker, "w").close()
    return dest


@lru_cache
def device() -> str:
    import torch

    # The TorchXRayVision weights hold millions of denormal floats; flushing them to zero made the ResNet-50 24x
    # faster on CPU with identical outputs (CXR14 benchmark, 2026-12-08). Set once, before any model loads.
    torch.set_flush_denormal(True)
    want = get_settings().device
    if want:
        return want
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"
