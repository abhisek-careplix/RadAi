"""Head-to-head TB triage accuracy for every RadAI engine on the same held-out test images.

The test set is the TB head's untouched 20% hold-out (training/tb/artifacts/tb_test_predictions.csv), so all
engines are compared on identical images that no CarePlix component was fitted or tuned on.

Engines scored (each only if available; results cached under data/eval/ so reruns are cheap):
  tb_head        CarePlix TB head probability (threshold fixed on development data)
  xrv_abnormal   TorchXRayVision: max score over lung-abnormality findings (general abnormality baseline)
  medsiglip      MedSigLIP zero-shot "upper-lobe opacity / cavitation (TB pattern)" preference
  medgemma:<tag> MedGemma 2 asked for a 0-100 TB likelihood (JSON-constrained), any OpenAI-compatible URL
  gemini         Gemini asked the same question (structured output)
  pipeline       The worklist rule the product uses: TB head flag OR Gemini "features compatible with TB"

Usage:
  python evaluate.py --engines tb_head,xrv_abnormal,medsiglip,medgemma,gemini \
      [--medgemma-url http://127.0.0.1:8095/v1 --medgemma-model medgemma-2-e4b --medgemma-tag e4b-q4-local]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import io
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
RADAI = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(RADAI / "api"))
from metrics import WHO_TRIAGE, at_threshold, summary  # noqa: E402
from paths import ACCURACY_PATH, ARTIFACTS_DIR, DATA_DIR  # noqa: E402

DATA = DATA_DIR
CACHE = DATA / "eval"
OUT = ACCURACY_PATH
TB_ART = ARTIFACTS_DIR

QUESTION = (
    "You are screening chest radiographs for pulmonary tuberculosis. Look at this chest X-ray. "
    "Does it show radiographic features of pulmonary tuberculosis (active or prior), such as upper-zone "
    "opacities, cavitation, nodular or fibrotic change, hilar lymphadenopathy, pleural effusion or a miliary "
    "pattern? Give your likelihood that this patient has TB-related abnormality on this image."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "tb_likelihood": {"type": "integer", "minimum": 0, "maximum": 100},
        "abnormal": {"type": "boolean"},
        "key_finding": {"type": "string"},
    },
    "required": ["tb_likelihood", "abnormal", "key_finding"],
}
LUNG = ["Atelectasis", "Consolidation", "Effusion", "Fibrosis", "Infiltration", "Lung Lesion", "Lung Opacity",
        "Mass", "Nodule", "Pleural_Thickening", "Pneumonia", "Pneumothorax"]


def test_set() -> list[dict]:
    with (TB_ART / "tb_test_predictions.csv").open() as f:
        return list(csv.DictReader(f))


def jpeg_bytes(path: Path, side: int = 896) -> bytes:
    im = Image.open(path).convert("RGB")
    im.thumbnail((side, side))
    b = io.BytesIO()
    im.save(b, format="JPEG", quality=92)
    return b.getvalue()


def cached_run(name: str, rows: list[dict], fn, workers: int = 1) -> dict[str, dict]:
    """Run fn(row) for rows not yet in data/eval/<name>.jsonl. Failures are recorded, not hidden."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{name}.jsonl"
    done: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            rec = json.loads(line)
            if "error" not in rec:
                done[rec["file"]] = rec
    todo = [r for r in rows if r["file"] not in done]
    print(f"{name}: {len(done)} cached, {len(todo)} to run", flush=True)
    t0 = time.time()
    def with_retry(r: dict) -> dict:
        # Network drops and rate limits are transient: back off and retry before recording a failure.
        for attempt in range(5):
            try:
                return fn(r)
            except Exception as e:  # noqa: BLE001
                transient = any(k in str(e) for k in ("429", "RESOURCE_EXHAUSTED", "nodename", "Broken pipe",
                                                      "ConnectError", "timed out", "503", "502"))
                if not transient or attempt == 4:
                    raise
                time.sleep(min(60, 4 * 2 ** attempt))
        raise RuntimeError("unreachable")

    with path.open("a") as f, cf.ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(with_retry, r): r for r in todo}
        for i, fut in enumerate(cf.as_completed(futs), 1):
            r = futs[fut]
            try:
                rec = {"file": r["file"], **fut.result()}
                done[r["file"]] = rec
            except Exception as e:  # noqa: BLE001
                rec = {"file": r["file"], "error": f"{type(e).__name__}: {str(e)[:200]}"}
            f.write(json.dumps(rec) + "\n")
            f.flush()
            if i % 10 == 0 or i == len(todo):
                print(f"  {name} {i}/{len(todo)} ({(time.time() - t0) / i:.1f}s/img)", flush=True)
    return done


_TOKEN = {"value": "", "exp": 0.0}


def gcloud_identity_token() -> str:
    """Identity token of the gcloud user, refreshed every 45 min (calls a private Cloud Run service)."""
    import subprocess

    if time.time() > _TOKEN["exp"]:
        _TOKEN["value"] = subprocess.run(["gcloud", "auth", "print-identity-token"], check=True,
                                         capture_output=True, text=True).stdout.strip()
        _TOKEN["exp"] = time.time() + 45 * 60
    return _TOKEN["value"]


def medgemma_fn(url: str, model: str, key: str = ""):
    import base64

    def run(r: dict) -> dict:
        img = base64.b64encode(jpeg_bytes(DATA / "tb" / "images" / r["file"])).decode()
        body = {
            "model": model, "temperature": 0, "max_tokens": 200,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_schema", "json_schema": {"name": "tb", "schema": SCHEMA}},
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}},
                {"type": "text", "text": QUESTION + " Answer in JSON."}]}],
        }
        if key == "google":  # running on Google Cloud: ID token from the metadata server
            from app.gcp import audience, id_token

            tok = id_token(audience(url))
        else:
            tok = gcloud_identity_token() if key == "gcloud" else key
        headers = {"Authorization": f"Bearer {tok}"} if tok else {}
        resp = httpx.post(url.rstrip("/") + "/chat/completions", json=body, headers=headers, timeout=600)
        resp.raise_for_status()
        text = resp.json()["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", text, re.S)
        j = json.loads(m.group(0) if m else text)
        return {"score": float(j["tb_likelihood"]) / 100, "abnormal": bool(j["abnormal"]),
                "key_finding": str(j.get("key_finding", ""))[:200]}

    return run


def gemini_fn():
    from google.genai import types
    from pydantic import BaseModel, Field

    from app.config import get_settings
    from app.models.gemini import client

    class Answer(BaseModel):
        tb_likelihood: int = Field(ge=0, le=100)
        abnormal: bool
        key_finding: str

    model = get_settings().gemini_model

    def run(r: dict) -> dict:
        resp = client().models.generate_content(
            model=model,
            contents=[types.Part.from_bytes(data=jpeg_bytes(DATA / "tb" / "images" / r["file"], 1536),
                                            mime_type="image/jpeg"), QUESTION],
            config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                               response_schema=Answer,
                                               thinking_config=types.ThinkingConfig(thinking_level="low")),
        )
        a = resp.parsed or Answer.model_validate_json(resp.text)
        return {"score": a.tb_likelihood / 100, "abnormal": a.abnormal, "key_finding": a.key_finding[:200],
                "model": model}

    return run, model


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="tb_head,xrv_abnormal,medsiglip,medgemma,gemini")
    ap.add_argument("--medgemma-url", default="http://127.0.0.1:8095/v1")
    ap.add_argument("--medgemma-model", default="medgemma-2-e4b")
    ap.add_argument("--medgemma-tag", default="e4b-q4-local")
    ap.add_argument("--medgemma-key", default="", help='bearer token, or "gcloud" for a private Cloud Run service')
    ap.add_argument("--workers", type=int, default=1)
    a = ap.parse_args()
    want = {e.strip() for e in a.engines.split(",")}

    rows = test_set()
    y_all = {r["file"]: int(r["label"]) for r in rows}
    site = {r["file"]: r["source"] for r in rows}
    split = json.loads((TB_ART / "split.json").read_text())
    thr = 0.5

    report = json.loads(OUT.read_text()) if OUT.exists() else {"engines": {}}
    report.update({
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "test_set": {"n": len(rows), "tb": sum(y_all.values()),
                     "sites": {s: sum(1 for r in rows if r["source"] == s) for s in sorted(set(site.values()))},
                     "source": "NIH Shenzhen + Montgomery TB CXR sets, 20% stratified hold-out"},
        "who_triage_target": WHO_TRIAGE,
        "split": {k: split[k] for k in ("seed", "dev", "test", "n_images", "n_tb")},
    })
    scores: dict[str, dict[str, float]] = {}

    def add(name: str, label: str, per_file: dict[str, float], thr_: float | None, prob: bool = False,
            extra: dict | None = None) -> None:
        files = [f for f in y_all if f in per_file]
        if not files:
            print(f"  {name}: no successful results, not scored", flush=True)
            return
        if len(files) < len(y_all):
            print(f"  {name}: {len(y_all) - len(files)} test images missing (errors)", flush=True)
        y = np.array([y_all[f] for f in files])
        s = np.array([per_file[f] for f in files])
        scores[name] = dict(zip(files, s))
        report["engines"][name] = {"label": label, "coverage": f"{len(files)}/{len(y_all)}",
                                   **summary(y, s, thr_, probability=prob), **(extra or {})}
        m = report["engines"][name]
        line = f"{name:22s} n={len(files)} AUC {m['auc']:.3f} [{m['auc_ci'][0]:.3f}-{m['auc_ci'][1]:.3f}]"
        if thr_ is not None:
            t = m["at_threshold"]
            line += f" · sens {t['sensitivity']:.3f} spec {t['specificity']:.3f} @ {thr_:.2f}"
        print(line, flush=True)

    if "tb_head" in want:
        for res_path in sorted(TB_ART.glob("tb_results_*.json")):
            v = json.loads(res_path.read_text())
            var = v["variant"]
            if var not in rows[0]:
                continue
            thr_std, thr_hi = v["thresholds"]["standard"], v["thresholds"]["high_sensitivity"]
            ext, ext_hi = v["external"], v["external"]["at_high_sensitivity"]
            hi = v["test_at_high_sensitivity"]

            def gm(t, e, auc=v["test"]["auc"], eauc=ext["auc"]):
                return {"test_auc": auc, "test_sensitivity": t["sensitivity"], "test_specificity": t["specificity"],
                        "external_auc": eauc, "external_sensitivity": e["sensitivity"],
                        "external_specificity": e["specificity"]}

            add(f"tb_head_{var}", f"CarePlix TB head · {v['backbone']}",
                {r["file"]: float(r[var]) for r in rows if r.get(var)}, thr_std, prob=True,
                extra={"variant": var, "backbone": v["backbone"], "version": v["version"],
                       "threshold_source": "development-set out-of-fold, ≥90% sensitivity",
                       "high_sensitivity": {**hi, "threshold": thr_hi},
                       "high_sensitivity_prespecified": v.get("high_sensitivity_prespecified", False),
                       "external": {k: ext[k] for k in ("train", "test", "n", "positives", "auc", "auc_ci",
                                                        "at_threshold", "roc")},
                       "external_high_sensitivity": ext_hi,
                       "gate_metrics": {"standard": gm(v["test"]["at_threshold"], ext["at_threshold"]),
                                        "high_sensitivity": gm(hi, ext_hi)}})
        # The engine's primary TB model (registry routing): the head that passes the performance gate.
        import os as _os

        pref = _os.getenv("PRIMARY_TB_HEAD", "tb_head_raddino")
        primary_head = next((k for k in (pref, "tb_head_raddino", "tb_head_medsiglip") if k in scores), None)
        if primary_head:
            thr = report["engines"][primary_head]["high_sensitivity"]["threshold"]
            scores["tb_head"] = scores[primary_head]

    if "xrv_abnormal" in want:
        z = np.load(DATA / "tb" / "features_xrv.npz")
        names = z["names"].tolist()
        idx = [names.index(n) for n in LUNG if n in names]
        sm = dict(zip(z["files"].tolist(), z["scores"][:, idx].max(axis=1)))
        add("xrv_abnormal", "TorchXRayVision (max lung finding)", {f: float(sm[f]) for f in y_all if f in sm}, 0.5,
            extra={"note": "General abnormality baseline; no TB head. 0.5 = XRV operating point."})

    if "medsiglip" in want and (DATA / "tb" / "features_medsiglip.npz").exists():
        z = np.load(DATA / "tb" / "features_medsiglip.npz")
        names = z["names"].tolist()
        k = names.index("Upper-lobe opacity or cavitation (TB pattern)")
        sm = dict(zip(z["files"].tolist(), z["x"][:, k]))
        add("medsiglip", "MedSigLIP zero-shot (TB pattern prompt)", {f: float(sm[f]) for f in y_all if f in sm}, 0.5)

    if "medgemma" in want:
        name = f"medgemma_{a.medgemma_tag}"
        res = cached_run(name, rows, medgemma_fn(a.medgemma_url, a.medgemma_model, a.medgemma_key), a.workers)
        add(name, f"MedGemma 2 ({a.medgemma_tag})", {f: r["score"] for f, r in res.items()}, 0.5,
            extra={"model": a.medgemma_model, "prompt": QUESTION,
                   "examples_missed": [{"file": f, "said": r["key_finding"]} for f, r in res.items()
                                       if y_all.get(f) == 1 and r["score"] < 0.5][:5]})

    if "gemini" in want:
        try:
            from app.models.gemini import client as _gemini_client

            _gemini_client()  # fail fast (no key / no Vertex config) instead of 160 failing calls
            fn, gm = gemini_fn()
            res = cached_run(f"gemini_{gm}", rows, fn, a.workers)
            add("gemini", f"Gemini ({gm})", {f: r["score"] for f, r in res.items()}, 0.5,
                extra={"model": gm, "prompt": QUESTION})
        except Exception as e:  # noqa: BLE001
            print(f"gemini skipped: {type(e).__name__}: {e}", flush=True)

    # Product triage rule: TB head flag OR Gemini says TB features.
    if scores.get("tb_head") and scores.get("gemini"):
        files = [f for f in y_all if f in scores["tb_head"] and f in scores["gemini"]]
        y = np.array([y_all[f] for f in files])
        flag = np.array([float(scores["tb_head"][f] >= thr or scores["gemini"][f] >= 0.6) for f in files])
        report["engines"]["pipeline_rule"] = {"label": "Engine rule: TB head (high-sens) flag OR independent reader ≥60",
                                              "n": len(files), "positives": int(y.sum()),
                                              "at_threshold": at_threshold(y, flag, 0.5)}

    OUT.write_text(json.dumps(report, indent=1, default=float))
    with (OUT.parent / "test_predictions.csv").open("w", newline="") as f:
        w = csv.writer(f)
        cols = sorted(scores)
        w.writerow(["file", "source", "label", *cols])
        for r in rows:
            w.writerow([r["file"], r["source"], r["label"],
                        *[f"{scores[c][r['file']]:.4f}" if r["file"] in scores[c] else "" for c in cols]])
    print("wrote", OUT)


if __name__ == "__main__":
    main()
