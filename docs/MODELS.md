# RadAI models: inventory, versions, locations and accuracy

As of 2026-12-08. Research prototype; not a medical device. A clinician reads every study and signs every report.

All models live in Google Cloud project **careplix-labs** (us-central1):

- **Versioned trained models + model cards:** `gs://careplix-labs-radai-models/registry/<model>/<version>/`
  (`model.joblib`, `results.json`, `MODEL_CARD.md`). Publish with `python deploy/gcp/publish_models.py`.
- **Vertex AI Model Registry:** a catalogue entry per model, `careplix-<model>` (no endpoint deployed, no cost).
- **Serving copies the API loads:** `gs://careplix-labs-radai-models/artifacts/` (written by the `radai-train` job).
- **MLflow tracking store:** `gs://careplix-labs-radai-models/mlflow/` (registered models `careplix-tb-head-*`).
- **Pre-trained weights:** `gs://careplix-labs-radai-models/plain/` (MedSigLIP, RAD-DINO) and `.../medgemma/` (GGUF).

Trained weights are not in this repository: the NIH dataset terms and the HAI-DEF derivative terms restrict
redistribution.

## Inventory

| Model | Kind and role | Version | Licence | Location | Vertex AI Model Registry |
|---|---|---|---|---|---|
| TB probe on RAD-DINO | Trained by CarePlix; **primary** TB model for non-commercial testing | tb-head-raddino-20261207 | Testing only (backbone conflicting; data not commercial) | `registry/tb-head-raddino/tb-head-raddino-20261207/` | careplix-tb-head-raddino |
| TB probe on MedSigLIP | Trained by CarePlix; shadow; best AUC | tb-head-medsiglip-20261207 | Backbone signed off; data not commercial | `registry/tb-head-medsiglip/tb-head-medsiglip-20261207/` | careplix-tb-head-medsiglip |
| TB probe on TorchXRayVision | Trained by CarePlix; shadow; fails gate | tb-head-xrv-20261207 | Testing only | `registry/tb-head-xrv/tb-head-xrv-20261207/` | careplix-tb-head-xrv |
| MedSigLIP 448 | Pre-trained (Google HAI-DEF): embeddings, zero-shot | google/medsiglip-448 | Commercial with conditions (signed off 2026-12-08) | `plain/medsiglip-448/` | careplix-medsiglip-448 |
| RAD-DINO | Pre-trained (Microsoft): embeddings | microsoft/rad-dino | Conflicting: MIT file, card says research only | `plain/rad-dino/` | careplix-rad-dino |
| MedGemma 2 26B-A4B | Pre-trained (Google HAI-DEF): reasoning, reports | Q4_K_M GGUF | Commercial with conditions (signed off) | `medgemma/medgemma-2-26b/` | careplix-medgemma-2-26b |
| MedGemma 2 E4B | Pre-trained (Google HAI-DEF): report drafting | Q4_K_M GGUF | Commercial with conditions (signed off) | `medgemma/medgemma-2-e4b/` | careplix-medgemma-2-e4b |
| MedGemma 1.5 4B | Pre-trained (Google HAI-DEF): alternative reader | Q4_K_M GGUF | Awaiting sign-off | `medgemma/medgemma-1.5-4b/` | careplix-medgemma-1.5-4b |
| TorchXRayVision densenet121-res224-all | Pre-trained (open source): 18 findings, Grad-CAM | release v1 | Weights licence unverified | downloaded at start-up | – |
| Gemini 3.8 Flash | Google hosted: quality check, independent read | gemini-3.8-flash | Google Cloud terms | Vertex AI US endpoint | – |

Paths are relative to `gs://careplix-labs-radai-models/`.

## Held-out accuracy (160 images, 79 TB; NIH Shenzhen + Montgomery)

| Engine | AUC (95% CI) | New-hospital AUC (95% CI) | Triage threshold: test sens / spec | New hospital sens / spec |
|---|---|---|---|---|
| TB probe on MedSigLIP | 0.983 (0.966–0.995) | 0.962 (0.919–0.993) | 89.9% / 93.8% | 93.1% / 93.8% |
| TB probe on RAD-DINO | 0.977 (0.959–0.992) | 0.955 (0.922–0.982) | 92.4% / 87.7% | 98.3% / 70.0% |
| TB probe on TorchXRayVision | 0.910 (0.859–0.953) | 0.447 (0.350–0.545) | 96.2% / 51.9% | 69.0% / 41.2% |
| Gemini 3.8 Flash | 0.794 (0.726–0.850) | – | 41.8% / 98.8% (at 50/100) | – |
| TorchXRayVision, no TB head | 0.722 (0.638–0.799) | – | 86.1% / 25.9% | – |
| MedGemma 2 E4B (4-bit) | 0.500 | – | 0% / 100% | – |
| MedSigLIP zero-shot | 0.474 (0.382–0.568) | – | – | – |

Performance gate (from the WHO TB triage target product profile): held-out AUC ≥ 0.90, sensitivity ≥ 90%,
specificity ≥ 70%; new-hospital AUC ≥ 0.85, sensitivity ≥ 90%, specificity ≥ 60%. Only the RAD-DINO probe passes
every threshold; the MedSigLIP probe misses held-out sensitivity by one case (71/79). The triage threshold was
pre-specified for MedSigLIP and chosen post-hoc for the other two probes. MedGemma 2 26B and 1.5 are not yet
evaluated (no Cloud Run GPU quota). Full protocol: `training/tb/train.py`, `training/eval/evaluate.py`.
