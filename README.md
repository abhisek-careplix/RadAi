# CarePlix RadAI

> Working name. "RadAI" collides with Rad AI Inc. (US radiology reporting); see `docs/PRODUCT.md` for the
> product definition (working name CarePlix Lung) and why it is built the way it is.

A reading tool for radiologists: AI triage of chest X-ray (TB and 37 findings), head CT, chest CT and bone X-ray,
then **Read** → **Report** (draft from verified findings, sign, addenda, print) → **Communicate** critical results →
**Track** follow-ups. The community **Screen** step (phone: symptoms and coughs) is parked for Phase 2 and off by
default. Built around the **CarePlix Engine**: a model-orchestration layer that, for each
task, uses only the best model that has passed **both** a licensing gate and a performance gate, and runs every
other model in shadow for evaluation.

> **Research prototype. Not a medical device. Not for clinical use.** AI outputs support, and never replace,
> review by a qualified clinician. Use de-identified data only.

## What it does

```
 modality / upload ──► Orthanc PACS (DICOM, DICOMweb, OHIF) ──► CarePlix Engine ──► Postgres ──► Next.js worklist
                              ▲                                     │                              + study viewer
                              └──── evidence map (Secondary Capture)┘                              + report editor
```

For every chest X-ray the engine:

1. **Runs backbones once**: MedSigLIP (core), RAD-DINO and TorchXRayVision (candidates).
2. **Routes each task** (TB screening, localisation, quality, report, second opinion) to the best model in
   `registry/models.yaml` that passes its gates. In `clinical` mode only gate-passing models are used. In `research`
   mode (sandbox default) the best available model is used and clearly labelled "not gate-cleared".
3. **Checks image quality** and gets an **independent second read** from Gemini, which sees only the image.
4. **Decides** with safety-first rules:
   - a non-diagnostic image is never auto-triaged;
   - a score inside the uncertainty band is *indeterminate* and goes to review;
   - disagreement can only *escalate* priority, never downgrade it.
5. **Drafts the report with MedGemma 2 from verified findings only.** A post-check flags any sentence that adds an
   unverified finding *or contradicts* a verified one (e.g. "lungs are clear" when TB evidence was flagged).
6. **Records an audit trace** of every model, version, gate status, timing, the image hash, and every human
   report save or sign-off.

## Accuracy (held-out, trained and evaluated in the cloud, 2026-12-08)

Same 160 held-out NIH images (79 TB) for every engine. "New hospital" = trained on Shenzhen only, tested on all
138 Montgomery images. The TB heads use the high-sensitivity operating point (≥95% sensitivity on development data).

| Engine | Held-out AUC (95% CI) | Test sens / spec | New-hospital AUC | New-hospital sens / spec | Gates |
|---|---|---|---|---|---|
| TB head · MedSigLIP probe (core) | **0.983** (0.966–0.995) | 89.9% / 93.8% | **0.962** | 93.1% / 93.8% | performance: misses 90% test sensitivity by one case (71/79) |
| TB head · RAD-DINO probe | 0.977 (0.959–0.992) | 92.4% / 87.7% † | 0.955 | 98.3% / 70.0% † | performance ✅ → **primary** in non-commercial testing; licence ❌ |
| TB head · TorchXRayVision probe | 0.910 (0.859–0.953) | 96.2% / 51.9% † | **0.447** | 69.0% / 41.2% | performance ❌ (site shortcuts) |
| Gemini 3.8 Flash, independent read | 0.794 (0.726–0.850) | 41.8% / 98.8% at 50/100 | – | – | escalation only |
| TorchXRayVision, max lung finding | 0.722 | 86.1% / 25.9% | – | – | not a TB screener |
| MedSigLIP zero-shot (TB prompt) | 0.474 | – | – | – | useless without a trained head |
| MedGemma 2 26B-A4B (4-bit, L4 GPU), TB question | 0.513 (0.500–0.532) | 0% / 100% | – | – | missed all 79 TB cases |
| MedGemma 2 E4B (4-bit), TB question | 0.500 | 0% / 100% | – | – | answered "no TB" for all 160 |
| MedGemma 1.5 4B (4-bit), TB question | 0.500 | 0% / 100% | – | – | answered "no TB" for all 160 |
| Rule: RAD-DINO head OR Gemini ≥ 60 | – | 94.9% / 86.4% | – | – | current engine behaviour |
| Rule: MedSigLIP head OR Gemini ≥ 60 | – | 91.1% / 92.6% | – | – | if MedSigLIP becomes primary |

† The high-sensitivity point was declared after these heads' first results were seen (post-hoc); it is
pre-specified for the MedSigLIP head. WHO TPP for a TB triage test: minimal ≥90% sensitivity with ≥70% specificity.
No MedGemma variant can screen for TB, so MedGemma only drafts reports from findings the gated TB head verified.
Details, ROC curves and CIs are on the app's **Accuracy** page (`training/eval/accuracy.json`).

### Screen step (phone): parked for Phase 2

Off by default: set `FEATURES=screening` on the API and build the web app with `NEXT_PUBLIC_FEATURE_SCREENING=1`.

| Part | How it decides | Status |
|---|---|---|
| WHO four-symptom screen + risk groups | Published rules (WHO 2021 screening guideline; NTEP vulnerable groups) | Live |
| Spoken answers → form | Gemini 3.8 Flash fills the form from the person's own words; the health worker confirms | Live |
| Cough quality gate | Counts coughs, checks noise and clipping; asks for a retake | Live |
| Cough TB score | Google HeAR embeddings + CarePlix cough heads trained on CODA TB DREAM | Waiting for HeAR and CODA access; research only until it passes its gate, then escalate-only |

### Modules beyond TB: matched against Qure.ai where Qure published numbers

Every module runs through the same engine: registry gates, escalate-only decisions, MedGemma drafts from verified
findings only (text-only, with a post-check that also flags any sentence about anatomy outside the exam), and a
Track follow-up from published rules. Licences are recorded but do not block research testing.

| Module (Qure product) | Models | Benchmark | CarePlix | Qure.ai, as published | Gate |
|---|---|---|---|---|---|
| Head CT bleed (qER) | ianpan/ct-head-hemorrhage-detection (MIT); TotalSegmentator bleed volume (optional) | CQ500, 488 scans, 3-reader majority | AUC **0.982** (0.973–0.990); held-out sens/spec **97.8% / 82.0%** | AUC 0.942 (0.919–0.965); 94.6% / 71.0% | **Passes** performance gate |
| Chest X-ray findings (qXR) | X-Raydar (37 findings), TorchXRayVision | NIH CXR14 official test split, 6,000-image stratified subset | X-Raydar mean AUC 0.791 over 14 findings (external to it) | no CXR14 result published | Research only (gate 0.85) |
| Chest CT nodules (qCT Lung) | MONAI lung nodule RetinaNet; also Sybil 1–6 y cancer risk, AI-CAC coronary calcium, LAA-950 emphysema | LUNA16 subset0, 89 scans / 112 nodules (held out from MONAI's training) | CPM **0.920** (0.870–0.966); sensitivity **92.9%** at 1 false positive per scan, 97.3% at 4; diameter error 0.45 mm | no LUNA16 or lesion-level result published (FDA K261517: scan-level AUROC 0.912 on its own 670 screening scans) | **Passes** performance gate |
| Bone X-ray fractures (qMSK) | CarePlix fracture head on MedSigLIP (served); RAD-DINO and combined heads compared; YOLOv8 boxes (paediatric wrist model) | FracAtlas held-out split, 817 images / 143 fractures | AUC **0.927** (0.899–0.951); 91.6% sensitivity at 72.4% specificity (95.8% / 59.4% at the high-sensitivity point) | no peer-reviewed or FDA figures; NICE HTG739 (2025): research only | Research only (specificity below 75%) |

Head CT operating point: thresholds set on one third of CQ500 at ≥95% sensitivity and scored on the other two
thirds (Qure chose theirs on all of CQ500). Intraventricular sensitivity is 78% (thresholds from 10 development
cases). Not yet covered: skull fracture, midline shift and mass effect (qER detects them). Chest CT runs end to end on
the hosted platform: a 121-slice LIDC scan took 22.7 minutes cold on 8 CPUs (lung mask 1.7, nodules 5.5, Sybil
ensemble 7.7, AI-CAC on the heart's slices only 7.2 minutes) and flagged 5 nodules, the largest 12.4 mm. Each
analysis runs inside a request the API sends to itself, so Cloud Run keeps the instance busy until it finishes. CT results arrive asynchronously, and the CT service streams a
keep-alive while it works so long requests are not dropped. Large studies upload in parts (Cloud Run caps a request
at 32 MB) and the CT service pulls the series from the PACS itself. The fracture head is a linear probe on frozen MedSigLIP features (RAD-DINO: AUC 0.886; both combined:
0.928); fine-tuning on fracture data (GPU) is the next step to reach the specificity gate. Details, per-finding
tables and caveats: the app's **Accuracy** page and `ct/eval/benchmarks/`, `training/eval/benchmarks/`.

### Uploads

DICOM with or without a `.dcm` extension or the Part 10 preamble (rewritten to Part 10 before it reaches the
PACS), including JPEG, JPEG-LS, JPEG 2000 and RLE compressed files; multi-frame files use their first frame. PNG,
JPEG, TIFF (8 or 16 bit), BMP and WebP images are wrapped as DICOM Secondary Capture. A CT series uploads as a zip
or as its DICOM files, in parts of up to 24 MB; a lone CT slice is stored and the reader is asked for the series.

## Licences (checked 2026-12-08 from primary sources; awaiting CarePlix legal sign-off)

| Model / data | Commercial use |
|---|---|
| MedSigLIP, MedGemma 2, MedGemma 1.5 (HAI-DEF terms) | Allowed **with conditions**: clinician in the loop, no automated healthcare decisions, Google not the device manufacturer, terms flow down to derivatives |
| RAD-DINO | Conflicting: MIT file, but card says research-only; trained on non-commercial data |
| TorchXRayVision weights | Unverified; trained on non-commercial data |
| X-Raydar, Ark+ | Prohibited (non-commercial licences) |
| TB-Net | Official weights link dead (404); AGPL/GPL inconsistent |
| MedRAX | Code Apache-2.0; bundled tool models are non-commercial |
| NIH Shenzhen + Montgomery | No licence; "do not share outside your research group/organisation". Used here for internal evaluation |
| Mendeley Pakistan TB set | CC BY 4.0: the clearest commercially usable public TB training set |

The registry (`registry/models.yaml`) records each of these. The licence gate reads it.

## Run locally (macOS, Apple silicon)

Prerequisites: Docker (Colima or Docker Desktop), Python 3.12 with `uv`, Node 22+, `llama.cpp` (`brew install llama.cpp`).

```bash
cp .env.example .env               # add GEMINI_API_KEY; keep the rest for local
make infra                         # Postgres + Orthanc (with OHIF + DICOMweb) in Docker
make setup                         # Python deps (torch with Apple GPU) + web deps
make medgemma                      # MedGemma 2 E4B GGUF on :8095 (downloads ~6.6 GB once)
make api                           # FastAPI on :8000
make web                           # Next.js on :3000  → http://localhost:3000
```

Gated models: accept the HAI-DEF terms on [google/medsiglip-448](https://huggingface.co/google/medsiglip-448) and
[google/medgemma-2-26B-A4B-it](https://huggingface.co/google/medgemma-2-26B-A4B-it), then run `hf auth login`.

### Train and evaluate

```bash
make tb-data                       # NIH Shenzhen + Montgomery, resized to 1024 px (~300 MB)
make tb-features                   # MedSigLIP, RAD-DINO, TorchXRayVision embeddings
make tb-train                      # TB-head candidates → training/tb/artifacts + MLflow (data/mlflow.db)
make eval                          # every engine on the same held-out set → training/eval/accuracy.json
make mlflow                        # MLflow UI on :5001
```

Trained weights and per-image predictions are **not** committed: the NIH data terms and the HAI-DEF derivative
terms restrict redistribution. Re-create them with the commands above. Production copies live in MLflow and the
private GCS bucket.

## Google Cloud: low-cost sandbox (project `careplix-labs`, region `us-central1`)

Everything runs in careplix-labs: serving, training and evaluation. There are no GPUs, every service scales to
zero and is capped at one instance, and there is no new always-on resource. Postgres uses the existing
`careplix-voice-labs` Cloud SQL instance, with RadAI's own `radai` and `radai_orthanc` databases capped at about 5
connections. A $50/month budget alert is set on the project.

```bash
gcloud auth login && gcloud auth application-default login
printf %s "hf_..." | gcloud secrets create hf-token --data-file=- --project careplix-labs   # gated Google models
deploy/gcp/deploy.sh all     # foundation | weights | build | deploy | data | job
gcloud run jobs execute radai-train --region us-central1 --project careplix-labs   # train + evaluate in the cloud
```

| Resource | Size | Role |
|---|---|---|
| `radai-web` | Cloud Run, 1 vCPU | Next.js UI behind IAP (careplix.com Google sign-in); proxies the API and Orthanc/OHIF |
| `radai-api` | Cloud Run, 4 vCPU, CPU only | CarePlix Engine: RAD-DINO TB head (primary for non-commercial testing), MedSigLIP, TorchXRayVision, Gemini 3.8 Flash via Vertex AI (US endpoint) |
| `radai-medgemma` | Cloud Run, 8 vCPU / 32 GiB, CPU only | llama.cpp router: fallback when the GPU service is absent |
| `radai-medgemma-gpu` | Cloud Run, NVIDIA L4, careplix-woundos europe-west1 | MedGemma 2 26B drafts reports (~5 s warm); shared with WoundOS via `deploy/gcp/gpu_switch.sh` |
| `radai-orthanc` | Cloud Run, 1 vCPU | Orthanc PACS + OHIF + DICOMweb; DICOM files in Postgres (one index connection) |
| `radai-ct` | Cloud Run, 8 vCPU / 32 GiB, CPU only | Head CT (ICH) and chest CT (nodules, Sybil, AI-CAC, emphysema) models; called by the API with an ID token |
| `radai-train` | Cloud Run Job, 8 vCPU | Features → TB heads → evaluation; writes `artifacts/` and the MLflow store to the bucket |
| `gs://careplix-labs-radai-models` | ~33 GB | `plain/` MedSigLIP + RAD-DINO, `medgemma/` GGUFs, `data/` NIH images (private), `artifacts/` TB heads + accuracy.json, `mlflow/` |

The API reads TB heads and the accuracy report from the bucket, so a training run updates the demo without
rebuilding an image. You pay only while a study is processed or a job runs. After idle, the first study takes a
few minutes while instances start and load models. On the L4 GPU MedGemma 26B drafts a report in about 5 s once
warm (about 5 minutes cold). Report drafting runs in europe-west1, where the only L4 quota is.

Only `radai-web` is reachable from the internet. Everything else is private, and services call each other with
Google ID tokens. The engine runs in **non-commercial testing** mode: the best performance-validated model
decides (today the RAD-DINO TB head), licence status is shown on every result, and HAI-DEF conditions are
enforced (decision support only, priority is a suggestion, reports are drafts until a named clinician signs them).

## Repository layout

```
api/            FastAPI service: app/engine (registry, gates, router, decisions, multi-module, Track), app/models
ct/             CT service: app/head.py (head CT bleeds), app/chest.py (nodules, risk, calcium, emphysema), eval/
registry/       models.yaml: tasks, gates, model and dataset licences
training/       tb/ (download, features, train), eval/ (head-to-head evaluation), metrics, MLflow tracking
web/            Next.js app on the Astryx design system: worklist, study viewer, report, Track, accuracy (screening: Phase 2)
docs/UX.md      Experience design: people, journeys J1–J6 with acceptance checks, verification
infra/          docker-compose for Postgres + Orthanc (OHIF, DICOMweb, new-study hook)
deploy/gcp/     Cloud Run / Cloud SQL / Cloud Build deployment
```

## Stack

OHIF and Orthanc (PACS and viewer) · PyTorch, Hugging Face Transformers, TorchXRayVision · llama.cpp (local) and
vLLM (GPU) for MedGemma · Google Gemini 3.8 Flash (Vertex AI, US endpoint) · FastAPI · PostgreSQL · Next.js · MLflow · Google Cloud Run.

Planned: Cornerstone3D in the in-app viewer; MONAI for fine-tuning image models (not needed for the current linear
probes); MedRAX-style tool interfaces where they don't bring in non-commercial models.

## Data citation

Jaeger S. et al., IEEE TMI 2014;33(2):233–245 · Candemir S. et al., IEEE TMI 2014;33(2):577–590 · U.S. National
Library of Medicine, Shenzhen No.3 People's Hospital, Guangdong Medical College.
