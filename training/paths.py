"""Where training reads data and writes artifacts. Defaults are the repo layout; a Cloud Run Job points them at the
private models bucket (mounted at /models) with RADAI_DATA_DIR / RADAI_ARTIFACTS_DIR / RADAI_ACCURACY_PATH."""
from __future__ import annotations

import os
from pathlib import Path

RADAI = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.getenv("RADAI_DATA_DIR", RADAI / "data"))
ARTIFACTS_DIR = Path(os.getenv("RADAI_ARTIFACTS_DIR", RADAI / "training" / "tb" / "artifacts"))
ACCURACY_PATH = Path(os.getenv("RADAI_ACCURACY_PATH", RADAI / "training" / "eval" / "accuracy.json"))
