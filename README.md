# CarePlix RadAI

Chest X-ray triage workspace built around the **CarePlix Engine**: a model-orchestration layer that, for each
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

## Accuracy (held-out, 2026-12-08)

Same 160 held-out images (79 TB) for every engine; external check = trained on Shenzhen only, tested on Montgomery.

| Engine | Test AUC (95% CI) | Sens / spec @ high-sens point | External AUC | External sens / spec | Gates |
|---|---|---|---|---|---|
| TB head · RAD-DINO probe | 0.977 (0.959–0.992) | 92.4% / 87.7% † | 0.955 | 98.3% / 70.0% † | performance ✅ · licence ❌ |
| TB head · TorchXRayVision probe | 0.910 (0.859–0.953) | 96.2% / 51.9% † | **0.447** | 69.0% / 41.2% | performance ❌ (site shortcuts) |
| TorchXRayVision, max lung finding (no TB head) | 0.722 | 86.1% / 25.9% @ 0.5 | – | – | – |
| MedGemma 2 E4B, 4-bit, local | **0.500** | 0% / 100% | – | – | answered "no TB" for all 160 |
| TB head · MedSigLIP probe (core) | pending Hugging Face access | | | | |
| MedGemma 2 26B, MedGemma 1.5 (bf16, GPU) | pending GCP deploy | | | | |

† The high-sensitivity operating point (≥95% sensitivity on development data) was declared after these heads'
standard-point results were seen. It is pre-specified only for the MedSigLIP head. Full details, ROC curves and CIs
are on the app's **Accuracy** page (`training/eval/accuracy.json`). WHO TPP for a TB triage test: minimal ≥90%
sensitivity with ≥70% specificity.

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

## Deploy to Google Cloud (sandbox: project `careplix-labs`, region `us-central1`)

```bash
gcloud auth login
printf %s "hf_..." | gcloud secrets create hf-token --data-file=- --project careplix-labs
deploy/gcp/deploy.sh all           # or: foundation | weights | build | deploy
```

| Service | Runs on | Role |
|---|---|---|
| `radai-web` | Cloud Run, IAP (Google sign-in) | Next.js UI; proxies the API and Orthanc/OHIF |
| `radai-api` | Cloud Run + NVIDIA L4 | CarePlix Engine, backbones, TB heads; Gemini via Vertex AI |
| `radai-medgemma` | Cloud Run + NVIDIA RTX PRO 6000 | vLLM serving MedGemma 2 26B-A4B (bf16) |
| `radai-orthanc` | Cloud Run | Orthanc PACS + OHIF + DICOMweb, files in Cloud SQL |
| `radai-pg` | Cloud SQL PostgreSQL 16 | RadAI tables, audit log, Orthanc index |
| `gs://careplix-labs-radai-models` | Cloud Storage | gated weights, mounted read-only |

Only `radai-web` is reachable from the internet, behind IAP. Everything else is private, and services call each
other with Google ID tokens.

## Repository layout

```
api/            FastAPI service: app/engine (registry, gates, router, decisions), app/models (adapters)
registry/       models.yaml: tasks, gates, model and dataset licences
training/       tb/ (download, features, train), eval/ (head-to-head evaluation), metrics, MLflow tracking
web/            Next.js app: worklist, study viewer, report editor, model registry, accuracy
infra/          docker-compose for Postgres + Orthanc (OHIF, DICOMweb, new-study hook)
deploy/gcp/     Cloud Run / Cloud SQL / Cloud Build deployment
```

## Stack

OHIF and Orthanc (PACS and viewer) · PyTorch, Hugging Face Transformers, TorchXRayVision · llama.cpp (local) and
vLLM (GPU) for MedGemma · Google Gemini (Vertex AI) · FastAPI · PostgreSQL · Next.js · MLflow · Google Cloud Run.

Planned: Cornerstone3D in the in-app viewer; MONAI for fine-tuning image models (not needed for the current linear
probes); MedRAX-style tool interfaces where they don't bring in non-commercial models.

## Data citation

Jaeger S. et al., IEEE TMI 2014;33(2):233–245 · Candemir S. et al., IEEE TMI 2014;33(2):577–590 · U.S. National
Library of Medicine, Shenzhen No.3 People's Hospital, Guangdong Medical College.
