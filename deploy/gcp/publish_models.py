"""Save every RadAI model in careplix-labs: versioned folders with model cards in the models bucket, plus a
Vertex AI Model Registry entry per model (catalogue only: no endpoint is deployed, so nothing is billed).

    python deploy/gcp/publish_models.py [--project careplix-labs] [--region us-central1]

Trained TB heads   gs://<bucket>/registry/<model id>/<version>/{model.joblib, results.json, MODEL_CARD.md}
Pre-trained models gs://<bucket>/registry/<model id>/MODEL_CARD.md, pointing at the weights already in the bucket
"""
from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

PRETRAINED = {
    "medsiglip-448": {
        "display": "MedSigLIP 448 (Google HAI-DEF)", "source": "google/medsiglip-448",
        "weights": "plain/medsiglip-448/", "image": "api", "role": "Image-text encoder; backbone for the CarePlix TB probe",
        "licence": "Health AI Developer Foundations terms; commercial use allowed with conditions (accepted 2026-12-08)",
        "paper": "MedGemma Technical Report, arXiv:2507.05201 (covers MedSigLIP)"},
    "rad-dino": {
        "display": "RAD-DINO (Microsoft)", "source": "microsoft/rad-dino",
        "weights": "plain/rad-dino/", "image": "api", "role": "Chest X-ray image encoder; backbone for the primary TB probe",
        "licence": "MIT licence file, model card says research use only; trained on non-commercial data (testing only)",
        "paper": "Exploring scalable medical image encoders beyond text supervision, arXiv:2401.10815"},
    "medgemma-2-26b": {
        "display": "MedGemma 2 26B-A4B (Q4_K_M GGUF)", "source": "google/medgemma-2-26B-A4B-it via ggml-org GGUF",
        "weights": "medgemma/medgemma-2-26b/", "image": "medgemma", "role": "Medical reasoning; report drafting (GPU)",
        "licence": "Health AI Developer Foundations terms; commercial use allowed with conditions (accepted 2026-12-08)",
        "paper": "Model card, Hugging Face google/medgemma-2-26B-A4B-it (released Dec 2026)"},
    "medgemma-2-e4b": {
        "display": "MedGemma 2 E4B (Q4_K_M GGUF)", "source": "google/medgemma-2-E4B-it via ggml-org GGUF",
        "weights": "medgemma/medgemma-2-e4b/", "image": "medgemma", "role": "Report drafting on CPU; offline use",
        "licence": "Health AI Developer Foundations terms; commercial use allowed with conditions (accepted 2026-12-08)",
        "paper": "Model card, Hugging Face google/medgemma-2-E4B-it (released Dec 2026)"},
    "medgemma-1.5-4b": {
        "display": "MedGemma 1.5 4B (Q4_K_M GGUF)", "source": "google/medgemma-1.5-4b-it via unsloth GGUF",
        "weights": "medgemma/medgemma-1.5-4b/", "image": "medgemma", "role": "Alternative image reader (Model panel)",
        "licence": "Health AI Developer Foundations terms; awaiting CarePlix sign-off",
        "paper": "MedGemma 1.5 technical report (see BRD clinical evidence)"},
}


def sh(*args: str, check: bool = True) -> str:
    r = subprocess.run(list(args), capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])}…: {r.stderr.strip()[:400]}")
    return r.stdout


def label(v: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "-" for c in v.lower())[:63]


def pct(v: float) -> str:
    return f"{100 * v:.1f}%"


def tb_card(res: dict, gate_passed: bool, location: str) -> str:
    t, hi, ext, exh = res["test"], res["test_at_high_sensitivity"], res["external"], res["external"]["at_high_sensitivity"]
    return f"""# CarePlix TB head on {res['backbone']} ({res['version']})

Research prototype. Not a medical device. Decision support only; a clinician reads every study.

## What it is
Logistic-regression probe on frozen {res['backbone']} image embeddings that scores a frontal chest X-ray for
radiographic features of pulmonary TB. Selected regularisation C={res['selected']['C']} by 5-fold CV.

## Training data
NIH/NLM Shenzhen + Montgomery TB chest X-ray sets (800 images, 394 TB). 640 development, 160 held-out test
(stratified by site and label, seed {res['seed']}). Licence: none stated; internal evaluation only.

## Operating points (set on development data)
- standard (>=90% dev sensitivity): threshold {res['thresholds']['standard']:.4f}
- high_sensitivity (>=95% dev sensitivity, used for triage): threshold {res['thresholds']['high_sensitivity']:.4f}
  ({'pre-specified' if res.get('high_sensitivity_prespecified') else 'chosen post-hoc'})

## Held-out results (n={t['n']}, {t['positives']} TB)
- AUC {t['auc']:.3f} (95% CI {t['auc_ci'][0]:.3f}-{t['auc_ci'][1]:.3f})
- Standard point: sensitivity {pct(t['at_threshold']['sensitivity'])}, specificity {pct(t['at_threshold']['specificity'])}
- High-sensitivity point: sensitivity {pct(hi['sensitivity'])}, specificity {pct(hi['specificity'])}
- Calibration: Brier {t['calibration']['brier']:.3f}, ECE {t['calibration']['ece']:.3f}

## New-hospital check (train Shenzhen, test Montgomery n={ext['n']})
- AUC {ext['auc']:.3f}; high-sensitivity point: sensitivity {pct(exh['sensitivity'])}, specificity {pct(exh['specificity'])}

## CarePlix gates
- Performance gate (WHO triage minimum + external check): {'PASSED' if gate_passed else 'NOT passed'}
- Licence gate: not passed (training data has no commercial licence) - non-commercial testing only

## Location
{location}
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="careplix-labs")
    ap.add_argument("--region", default="us-central1")
    a = ap.parse_args()
    bucket = f"gs://{a.project}-radai-models"
    ar = f"{a.region}-docker.pkg.dev/{a.project}/radai"
    g = ["--project", a.project]
    tmp = Path(tempfile.mkdtemp())
    sh("gcloud", "storage", "cp", f"{bucket}/artifacts/tb_results_*.json", f"{bucket}/artifacts/accuracy.json", str(tmp), *g)
    acc = json.loads((tmp / "accuracy.json").read_text())
    existing = {m["displayName"]: m["name"] for m in json.loads(sh(
        "gcloud", "ai", "models", "list", "--region", a.region, "--format=json", *g) or "[]")}
    out = []

    def register(display: str, artifact_uri: str, image: str, labels: dict, description: str) -> str:
        args = ["gcloud", "ai", "models", "upload", "--region", a.region, "--display-name", display,
                "--artifact-uri", artifact_uri, "--container-image-uri", image, "--description", description[:1900],
                "--labels", ",".join(f"{k}={label(v)}" for k, v in labels.items()), *g]
        if display in existing:
            args += ["--parent-model", existing[display]]
        sh(*args)
        return "new version" if display in existing else "registered"

    for p in sorted(tmp.glob("tb_results_*.json")):
        res = json.loads(p.read_text())
        var, ver = res["variant"], res["version"]
        mid = f"tb-head-{var}"
        gm = (acc["engines"].get(f"tb_head_{var}") or {}).get("gate_metrics", {}).get("high_sensitivity", {})
        gate = bool(gm) and gm["test_auc"] >= 0.9 and gm["test_sensitivity"] >= 0.9 and gm["test_specificity"] >= 0.7 \
            and gm["external_auc"] >= 0.85 and gm["external_sensitivity"] >= 0.9 and gm["external_specificity"] >= 0.6
        dest = f"{bucket}/registry/{mid}/{ver}/"
        card = tmp / f"{mid}.md"
        card.write_text(tb_card(res, gate, f"{dest} (model.joblib, results.json, MODEL_CARD.md); MLflow model "
                                           f"careplix-tb-head-{var}; Vertex AI Model Registry careplix-{mid}"))
        sh("gcloud", "storage", "cp", f"{bucket}/artifacts/tb_head_{var}.joblib", dest + "model.joblib", *g)
        sh("gcloud", "storage", "cp", str(p), dest + "results.json", *g)
        sh("gcloud", "storage", "cp", str(card), dest + "MODEL_CARD.md", *g)
        t = res["test"]
        state = register(f"careplix-{mid}", dest, f"{ar}/api:latest",
                         {"app": "radai", "kind": "tb-head", "backbone": var, "version": ver,
                          "performance-gate": "passed" if gate else "not-passed", "licence-gate": "not-passed",
                          "test-auc": f"{t['auc']:.3f}".replace(".", "_"),
                          "external-auc": f"{res['external']['auc']:.3f}".replace(".", "_")},
                         f"CarePlix TB probe on {res['backbone']}. Held-out AUC {t['auc']:.3f}, new-hospital AUC "
                         f"{res['external']['auc']:.3f}. Non-commercial testing. Card: {dest}MODEL_CARD.md")
        out.append((mid, ver, dest, state))

    for mid, m in PRETRAINED.items():
        dest = f"{bucket}/registry/{mid}/"
        card = tmp / f"{mid}.md"
        card.write_text(f"# {m['display']}\n\nRole in RadAI: {m['role']}\n\nSource: {m['source']}\n\n"
                        f"Weights: {bucket}/{m['weights']}\n\nLicence: {m['licence']}\n\nReference: {m['paper']}\n\n"
                        "Pre-trained by its publisher; not trained by CarePlix. Decision support only.\n")
        sh("gcloud", "storage", "cp", str(card), dest + "MODEL_CARD.md", *g)
        state = register(f"careplix-{mid}", f"{bucket}/{m['weights']}", f"{ar}/{m['image']}:latest",
                         {"app": "radai", "kind": "pretrained", "model": mid}, f"{m['display']}: {m['role']}. "
                         f"Licence: {m['licence']}. Card: {dest}MODEL_CARD.md")
        out.append((mid, "pretrained", f"{bucket}/{m['weights']}", state))

    for row in out:
        print(" | ".join(row))


if __name__ == "__main__":
    main()
