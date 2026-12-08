"""CarePlix CT service (Cloud Run `radai-ct`): head CT (qER-class) and chest CT (qCT-class) modules.

The RadAI API sends an Orthanc series id to /analyze/<module>/series/<id> (this service pulls the series from the
PACS: Cloud Run caps a request at 32 MB, too small for CT), or posts a small series archive (zip of DICOM) to
/analyze/<module>; the module returns findings
in the common shape below, which the CarePlix Engine gates, explains and stores. Heavy CT dependencies
(MONAI, nnU-Net/TotalSegmentator, Sybil) live here, not in the API image.

Module contract - `app.<module>.analyze(series: Series) -> dict`:
  {
    "findings": [{"name": str, "score": float 0-1, "threshold": float, "flag": bool,
                  "model": str, "detail": str?, "location": str?, "volume_ml": float?, "box_zyx_mm": [...]?}],
    "measurements": {name: {"value": float, "unit": str, "model": str}},
    "evidence": [{"slice": int, "kind": str, "label": str}],     # slices worth showing a reader
    "models": {model_id: {"version": str, "seconds": float, "state": "completed"|"failed", "detail": str?}}
  }
A model that fails is reported as failed; the module never invents a score.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import threading
import time
from collections.abc import Callable

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from .series import load_zip

MODULES = {"head_ct": "app.head", "chest_ct": "app.chest"}
app = FastAPI(title="CarePlix CT service", version="0.1.0",
              description="Research prototype. Not a medical device. Decision support only.")


@app.get("/health")
def health() -> dict:
    return {"ok": True, "modules": list(MODULES)}


HEARTBEAT_S = 15


def _json_default(o):
    if hasattr(o, "item"):  # numpy scalar
        return o.item()
    if hasattr(o, "tolist"):
        return o.tolist()
    raise TypeError(f"not JSON serialisable: {type(o).__name__}")


def _streamed(work: Callable[[], dict]) -> StreamingResponse:
    """A chest CT takes 20+ minutes on CPU when cold. A connection that stays silent that long gets dropped on the
    way back to the API (seen at ~20 min), so this sends a space every HEARTBEAT_S seconds until the result is ready
    (leading whitespace is valid JSON). The status is then already 200, so errors come back as {"error": ...}."""
    box: dict = {}

    def run() -> None:
        try:
            box["out"] = work()
        except HTTPException as e:
            box["out"] = {"error": str(e.detail), "status": e.status_code}
        except Exception as e:  # noqa: BLE001
            box["out"] = {"error": f"{type(e).__name__}: {str(e)[:300]}", "status": 500}

    t = threading.Thread(target=run, daemon=True)
    t.start()

    def body():
        while t.is_alive():
            t.join(HEARTBEAT_S)
            if t.is_alive():
                yield b" "
        yield json.dumps(box["out"], default=_json_default).encode()

    return StreamingResponse(body(), media_type="application/json")


def _run(module: str, data: bytes, t0: float) -> dict:
    if module not in MODULES:
        raise HTTPException(404, f"Unknown module {module}")
    try:
        series = load_zip(data)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"Could not read the CT series: {type(e).__name__}: {str(e)[:200]}") from None
    out = importlib.import_module(MODULES[module]).analyze(series)
    out["series"] = {**series.meta, "spacing_mm": series.spacing, "shape": list(series.hu.shape)}
    out["input_sha256"] = hashlib.sha256(data).hexdigest()
    out["seconds"] = round(time.monotonic() - t0, 2)
    return out


@app.post("/analyze/{module}")
def analyze(module: str, file: UploadFile = File(...)) -> StreamingResponse:
    if module not in MODULES:
        raise HTTPException(404, f"Unknown module {module}")
    data, t0 = file.file.read(), time.monotonic()
    return _streamed(lambda: _run(module, data, t0))


@app.post("/analyze/{module}/series/{series_id}")
def analyze_series(module: str, series_id: str) -> StreamingResponse:
    """Pull the series from the Orthanc PACS, then analyse it (no request-size limit)."""
    from .pacs import series_archive

    if module not in MODULES:
        raise HTTPException(404, f"Unknown module {module}")

    def work() -> dict:
        t0 = time.monotonic()
        try:
            data = series_archive(series_id)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Could not fetch series {series_id} from the PACS: {type(e).__name__}: "
                                     f"{str(e)[:200]}") from None
        fetched = time.monotonic() - t0
        out = _run(module, data, t0)
        out["fetch_seconds"] = round(fetched, 2)
        return out

    return _streamed(work)
