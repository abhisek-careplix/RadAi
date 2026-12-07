"""Model engines. Each loads lazily on first use and is cached for the life of the process."""
from __future__ import annotations

import threading
from functools import lru_cache

from ..config import get_settings

GPU_LOCK = threading.Lock()  # one inference at a time: keeps peak GPU/unified memory bounded


@lru_cache
def device() -> str:
    import torch

    want = get_settings().device
    if want:
        return want
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"
