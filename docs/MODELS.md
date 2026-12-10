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
| Gemini 3.8 Flash | Google hosted: quality check, independent read, spoken symptom answers to the screening form | gemini-3.8-flash | Google Cloud terms | Vertex AI US endpoint | – |
| Google HeAR | Pre-trained (Google HAI-DEF): cough embeddings for the Screen step | google/hear-pytorch | HAI-DEF terms; sign-off pending. Weights gated: accept terms on Hugging Face | `plain/hear-pytorch/` (after access) | – |
| Cough head on HeAR (cough only; cough + clinical) | Trained by CarePlix: TB likelihood from five solicited coughs | not trained yet | Testing only (CODA data terms) | `artifacts/cough_head_hear*.joblib` (after training) | – |

| X-Raydar CV | Pre-trained (Warwick, Lancet Digit Health 2024): 37 chest X-ray findings + urgency | dnamodel/xraydar-cv | Academic, non-commercial only (Warwick Ventures licence for products) | `plain/xraydar-cv/` | – |
| Fracture head on MedSigLIP (served), RAD-DINO, both | Trained by CarePlix on FracAtlas (CC BY 4.0): image-level fracture score | fracture-head-<variant>-20261208 | MedSigLIP: HAI-DEF terms; RAD-DINO: research only | `artifacts/fracture_head_*.joblib` | – |
| YOLOv8s bone fracture | Pre-trained (Ju & Cai 2023, GRAZPEDWRI-DX): boxes only | release Trained_model | MIT weights; ultralytics runtime AGPL-3.0 | `plain/fracture-yolov8/best.pt` | – |
| CT head haemorrhage detector | Pre-trained (Ian Pan, RSNA ICH 2019): any ICH + 5 subtypes | rev 21d5a897 | MIT (RSNA training data terms unclear) | `plain/ct-head-hemorrhage-detection/` | – |
| TotalSegmentator cerebral_bleed / total-fast | Pre-trained: bleed volume; lung lobes for emphysema and nodule location | 2.18.0 | Apache-2.0 | `plain/totalsegmentator-*/` | – |
| MONAI lung_nodule_ct_detection | Pre-trained (MONAI zoo, LUNA16 fold 0): nodule boxes and size | bundle 0.6.8 | Apache-2.0 | `plain/lung_nodule_ct_detection/` | – |
| Sybil | Pre-trained (MIT Jameel Clinic, JCO 2023): 1–6 year lung cancer risk | 5-model ensemble, v1.5.0 checkpoints | MIT | `plain/sybil/` | – |
| AI-CAC | Pre-trained (VA, NEJM AI 2025): coronary calcium on non-gated CT | v1.0.0 | MIT | `plain/ai-cac/` | – |

Paths are relative to `gs://careplix-labs-radai-models/`.

## Modules beyond TB (benchmarks in `training/eval/benchmarks/` and `ct/eval/benchmarks/`)

| Module | Benchmark | Result | Qure.ai published | Gate |
|---|---|---|---|---|
| Head CT bleed | CQ500 (488 scans) | AUC 0.982 (0.973–0.990); held-out sens 97.8%, spec 82.0% (≥95% dev-sensitivity point) | qER AUC 0.942; 94.6% / 71.0% | ich_detect: passes performance gate |
| Chest X-ray findings | NIH CXR14, 6,000 test images | X-Raydar mean AUC 0.791 (14 findings; best on atelectasis, mass, pneumonia, pneumothorax, pleural thickening); TorchXRayVision ResNet-50 0.818 but trained on NIH (optimistic) | none on CXR14 | findings: research only (0.85) |
| Chest CT nodules | LUNA16 subset0 (89 scans, 112 nodules) | CPM 0.920 (0.870–0.966); sensitivity 92.9% at 1 FP/scan, 97.3% at 4; <6 mm nodules 85%; diameter MAE 0.45 mm | qCT Lung: no LUNA16 result (FDA K261517 scan-level AUROC 0.912 on its own set) | nodule_detect: passes performance gate |
| Bone X-ray fractures | FracAtlas held-out split (817 images, 143 fractured) | MedSigLIP head (served) AUC 0.927 (0.899–0.951): 91.6% / 72.4% (standard), 95.8% / 59.4% (high-sensitivity); combined head 0.928; RAD-DINO head 0.886; YOLOv8 (paediatric wrist) 0.613 | qMSK: none published | fracture_detect: research only (specificity 59.4% < 75%) |

## Held-out accuracy (160 images, 79 TB; NIH Shenzhen + Montgomery)

| Engine | AUC (95% CI) | New-hospital AUC (95% CI) | Triage threshold: test sens / spec | New hospital sens / spec |
|---|---|---|---|---|
| TB probe on MedSigLIP | 0.983 (0.966–0.995) | 0.962 (0.919–0.993) | 89.9% / 93.8% | 93.1% / 93.8% |
| TB probe on RAD-DINO | 0.977 (0.959–0.992) | 0.955 (0.922–0.982) | 92.4% / 87.7% | 98.3% / 70.0% |
| TB probe on TorchXRayVision | 0.910 (0.859–0.953) | 0.447 (0.350–0.545) | 96.2% / 51.9% | 69.0% / 41.2% |
| Gemini 3.8 Flash | 0.794 (0.726–0.850) | – | 41.8% / 98.8% (at 50/100) | – |
| TorchXRayVision, no TB head | 0.722 (0.638–0.799) | – | 86.1% / 25.9% | – |
| MedGemma 2 26B-A4B (4-bit, L4 GPU) | 0.513 (0.500–0.532) | – | 0% / 100% (at 50/100) | – |
| MedGemma 2 E4B (4-bit) | 0.500 | – | 0% / 100% | – |
| MedGemma 1.5 4B (4-bit) | 0.500 | – | 0% / 100% | – |
| MedSigLIP zero-shot | 0.474 (0.382–0.568) | – | – | – |

Performance gate (from the WHO TB triage target product profile): held-out AUC ≥ 0.90, sensitivity ≥ 90%,
specificity ≥ 70%; new-hospital AUC ≥ 0.85, sensitivity ≥ 90%, specificity ≥ 60%. Only the RAD-DINO probe passes
every threshold; the MedSigLIP probe misses held-out sensitivity by one case (71/79). The triage threshold was
pre-specified for MedSigLIP and chosen post-hoc for the other two probes. Every MedGemma variant answered "no TB" for
nearly every image (all 79 TB cases missed), so MedGemma never screens: it only drafts reports from findings the
gated TB model has verified. Full protocol: `training/tb/train.py`, `training/eval/evaluate.py`.

## Cough step (Screen, parked for Phase 2)

The cough heads are trained on the CODA TB DREAM solicited-cough set (Synapse syn31472953: 1,105 training
participants, adults with two or more weeks of cough at TB clinics in 7 countries, sputum Xpert/culture reference)
with `training/cough/train.py`. Gate (`cough_screen` in `registry/models.yaml`): held-out AUC ≥ 0.80, sensitivity
≥ 90%, specificity ≥ 70% (WHO triage TPP). Until a head passes, its score is shown as research only and never
changes the screening suggestion; once it passes it may only escalate (add people to the X-ray list).
