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
| MedGemma 2 E4B (4-bit), TB question | 0.500 | 0% / 100% | – | – | answered "no TB" for all 160 |
| Rule: RAD-DINO head OR Gemini ≥ 60 | – | 94.9% / 86.4% | – | – | current engine behaviour |
| Rule: MedSigLIP head OR Gemini ≥ 60 | – | 91.1% / 92.6% | – | – | if MedSigLIP becomes primary |

† The high-sensitivity point was declared after these heads' first results were seen (post-hoc); it is
pre-specified for the MedSigLIP head. WHO TPP for a TB triage test: minimal ≥90% sensitivity with ≥70% specificity.
MedGemma 2 26B and 1.5 are pending (CPU-only until Cloud Run GPU quota is granted). Details, ROC curves and CIs
are on the app's **Accuracy** page (`training/eval/accuracy.json`).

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
| `radai-medgemma` | Cloud Run, 8 vCPU / 32 GiB, CPU only | llama.cpp router: MedGemma 2 E4B drafts reports; MedGemma 2 26B and 1.5 load on demand in the Model panel |
| `radai-orthanc` | Cloud Run, 1 vCPU | Orthanc PACS + OHIF + DICOMweb; DICOM files in Postgres (one index connection) |
| `radai-train` | Cloud Run Job, 8 vCPU | Features → TB heads → evaluation; writes `artifacts/` and the MLflow store to the bucket |
| `gs://careplix-labs-radai-models` | ~33 GB | `plain/` MedSigLIP + RAD-DINO, `medgemma/` GGUFs, `data/` NIH images (private), `artifacts/` TB heads + accuracy.json, `mlflow/` |

The API reads TB heads and the accuracy report from the bucket, so a training run updates the demo without
rebuilding an image. You pay only while a study is processed or a job runs. After idle, the first study takes a
few minutes while instances start and load models, and MedGemma takes about a minute per report on CPU.
MedGemma 26B loads from the bucket too slowly on CPU to draft every report; put `radai-medgemma` on an L4 GPU
for that.

Only `radai-web` is reachable from the internet. Everything else is private, and services call each other with
Google ID tokens. The engine runs in **non-commercial testing** mode: the best performance-validated model
decides (today the RAD-DINO TB head), licence status is shown on every result, and HAI-DEF conditions are
enforced (decision support only, priority is a suggestion, reports are drafts until a named clinician signs them).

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
vLLM (GPU) for MedGemma · Google Gemini 3.8 Flash (Vertex AI, US endpoint) · FastAPI · PostgreSQL · Next.js · MLflow · Google Cloud Run.

Planned: Cornerstone3D in the in-app viewer; MONAI for fine-tuning image models (not needed for the current linear
probes); MedRAX-style tool interfaces where they don't bring in non-commercial models.

## Data citation

Jaeger S. et al., IEEE TMI 2014;33(2):233–245 · Candemir S. et al., IEEE TMI 2014;33(2):577–590 · U.S. National
Library of Medicine, Shenzhen No.3 People's Hospital, Guangdong Medical College.
