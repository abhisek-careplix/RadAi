#!/usr/bin/env bash
# CarePlix RadAI → Google Cloud, LOW-COST SANDBOX (project careplix-labs, us-central1). Idempotent: re-run to update.
#
# Cost design: no GPUs, every service scales to zero and is capped at one instance; MedGemma, Orthanc and the web
# app use request-based billing (no charge while idle); only the API keeps CPU between requests (analysis runs
# after the upload returns); no new always-on resources
# (Postgres lives on the existing careplix-voice-labs instance, capped at ~5 connections). A budget alert is
# created on the project's billing account.
#
#   radai-web       Cloud Run  1 vCPU / 512Mi   Next.js UI, Google sign-in via IAP; proxies API + Orthanc/OHIF
#   radai-api       Cloud Run  4 vCPU / 8Gi     CarePlix Engine: MedSigLIP + TB head (CPU); Gemini via Vertex AI
#   radai-medgemma  Cloud Run  8 vCPU / 32Gi    llama.cpp router on CPU: MedGemma 2 26B, MedGemma 2 E4B, MedGemma 1.5 (4-bit GGUF)
#   radai-orthanc   Cloud Run  1 vCPU / 2Gi     Orthanc PACS + OHIF + DICOMweb; DICOM files stored in Cloud SQL
#   Cloud SQL       careplix-voice-labs (existing db-f1-micro, shared): databases radai + radai_orthanc, user radai
#   gs://<project>-radai-models                 MedSigLIP + MedGemma GGUF weights, mounted read-only
#
# Only radai-web is reachable from the internet (behind IAP). Everything else is private Cloud Run IAM;
# services call each other with Google ID tokens.
#
# Prerequisites: gcloud auth login (as a careplix-labs owner/editor) and a Hugging Face token whose account has
# accepted the HAI-DEF terms for google/medsiglip-448, stored once with:
#   printf %s "hf_..." | gcloud secrets create hf-token --data-file=- --project careplix-labs
set -euo pipefail

PROJECT=${PROJECT:-careplix-labs}
REGION=${REGION:-us-central1}
IAP_MEMBERS=${IAP_MEMBERS:-domain:careplix.com}   # who may open the web app
BUDGET_USD=${BUDGET_USD:-50}                       # monthly budget alert for the project
GEMINI_MODEL=${GEMINI_MODEL:-gemini-3.8-flash}
MG_GPU=${MG_GPU:-0}   # 1: MedGemma on an NVIDIA L4 (needs Cloud Run GPU quota: g.co/cloudrun/gpu-quota); 0: CPU only
if [ "$MG_GPU" = 1 ]; then MG_DRAFT=${MG_DRAFT:-medgemma-2-26b}; else MG_DRAFT=${MG_DRAFT:-medgemma-2-e4b}; fi
MG_READERS=${MG_READERS:-medgemma-2-26b,medgemma-2-e4b,medgemma-1.5-4b}   # on-demand Model panel readers
STEP=${1:-all}

ROOT=$(cd "$(dirname "$0")/../.." && pwd)                 # radai/
NUM=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
AR="$REGION-docker.pkg.dev/$PROJECT/radai"
BUCKET="$PROJECT-radai-models"
SQL=${SQL:-careplix-voice-labs}   # existing shared instance (CarePlix Voice); RadAI adds its own databases
CONN="$PROJECT:$REGION:$SQL"
url() { echo "https://$1-$NUM.$REGION.run.app"; }
WEB=$(url radai-web); API=$(url radai-api); ORTHANC=$(url radai-orthanc); MG=$(url radai-medgemma)
MGG=$(url radai-medgemma-gpu); [ "$MG_GPU" = 1 ] && MGURL=$MGG || MGURL=$MG
g() { gcloud --project "$PROJECT" --quiet "$@"; }
secret() {  # secret <name> <value-if-new>
  g secrets describe "$1" >/dev/null 2>&1 || printf %s "$2" | g secrets create "$1" --data-file=- --replication-policy=automatic >/dev/null
}
sa() { echo "radai-$1@$PROJECT.iam.gserviceaccount.com"; }
log() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
LABELS="--labels=app=radai,env=sandbox"

foundation() {
  log "APIs (all pay-per-use; nothing here has a standing charge except Cloud SQL)"
  g services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
    sqladmin.googleapis.com secretmanager.googleapis.com aiplatform.googleapis.com storage.googleapis.com \
    iap.googleapis.com billingbudgets.googleapis.com cloudbilling.googleapis.com

  log "Artifact Registry (keeps only the 3 newest images per service), bucket, service accounts"
  if ! g artifacts repositories describe radai --location "$REGION" >/dev/null 2>&1; then
    g artifacts repositories create radai --repository-format=docker --location "$REGION" $LABELS
  fi
  cat > /tmp/radai-ar-cleanup.json <<'JSON'
[{"name": "keep-3", "action": {"type": "Keep"}, "mostRecentVersions": {"keepCount": 3}},
 {"name": "delete-old", "action": {"type": "Delete"}, "condition": {"olderThan": "1d"}}]
JSON
  g artifacts repositories set-cleanup-policies radai --location "$REGION" --policy /tmp/radai-ar-cleanup.json --no-dry-run >/dev/null
  g storage buckets describe "gs://$BUCKET" >/dev/null 2>&1 ||
    g storage buckets create "gs://$BUCKET" --location "$REGION" --uniform-bucket-level-access --default-storage-class STANDARD
  for s in web api orthanc medgemma train; do
    g iam service-accounts describe "$(sa $s)" >/dev/null 2>&1 ||
      g iam service-accounts create "radai-$s" --display-name "RadAI $s"
  done
  for s in api train; do
    g projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$(sa $s)" --role roles/aiplatform.user --condition=None >/dev/null
  done
  g storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$(sa train)" --role roles/storage.objectAdmin >/dev/null
  for s in api orthanc; do
    g projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$(sa $s)" --role roles/cloudsql.client --condition=None >/dev/null
  done
  for s in api medgemma; do
    g storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$(sa $s)" --role roles/storage.objectViewer >/dev/null
  done

  log "Cloud SQL: RadAI databases + user on the shared $SQL instance (no new instance)"
  g sql instances describe "$SQL" >/dev/null || { echo "Cloud SQL instance $SQL not found"; exit 1; }
  if ! g secrets describe radai-database-url >/dev/null 2>&1; then
    DBPW=$(openssl rand -hex 18)
    g sql users create radai --instance "$SQL" --password "$DBPW" >/dev/null 2>&1 || g sql users set-password radai --instance "$SQL" --password "$DBPW"
    secret radai-db-password "$DBPW"
    secret radai-database-url "postgresql+psycopg://radai:$DBPW@/radai?host=/cloudsql/$CONN"
  fi
  for db in radai radai_orthanc; do g sql databases describe "$db" --instance "$SQL" >/dev/null 2>&1 || g sql databases create "$db" --instance "$SQL"; done

  log "Secrets"
  secret radai-orthanc-password "$(openssl rand -hex 16)"
  OPW=$(g secrets versions access latest --secret radai-orthanc-password)
  secret radai-orthanc-users "{\"radai\": \"$OPW\"}"
  secret radai-webhook-token "$(openssl rand -hex 24)"
  grant() { g secrets add-iam-policy-binding "$1" --member "serviceAccount:$(sa "$2")" --role roles/secretmanager.secretAccessor >/dev/null; }
  for k in radai-orthanc-password radai-webhook-token radai-database-url; do grant "$k" api; done
  grant radai-orthanc-password web
  for k in radai-orthanc-users radai-webhook-token radai-db-password; do grant "$k" orthanc; done

  budget
}

budget() {
  log "Budget alert: \$$BUDGET_USD/month on $PROJECT (50/90/100% emails to billing admins)"
  BA=$(gcloud billing projects describe "$PROJECT" --format='value(billingAccountName)' 2>/dev/null | sed 's#billingAccounts/##')
  if [ -z "$BA" ]; then echo "  no billing account visible to this login; create the budget in the console"; return; fi
  if gcloud billing budgets list --billing-account "$BA" --format='value(displayName)' 2>/dev/null | grep -qx "radai-sandbox"; then
    echo "  budget exists"; return
  fi
  gcloud billing budgets create --billing-account "$BA" --display-name radai-sandbox \
    --budget-amount "${BUDGET_USD}USD" --filter-projects "projects/$PROJECT" \
    --threshold-rule percent=0.5 --threshold-rule percent=0.9 --threshold-rule percent=1.0 >/dev/null \
    || echo "  could not create the budget (needs Billing Account Administrator); create it in the console"
}

weights() {
  log "MedGemma family (2 26B, 2 E4B, 1.5) GGUF -> gs://$BUCKET/medgemma/<model id>/ (ungated builds)"
  if ! gcloud storage ls "gs://$BUCKET/medgemma/medgemma-1.5-4b/" >/dev/null 2>&1; then
    g builds submit --no-source --config "$ROOT/deploy/gcp/cloudbuild-gguf.yaml" --region "$REGION" --substitutions "_BUCKET=$BUCKET"
  else echo "  already present"; fi
  log "MedSigLIP + RAD-DINO -> gs://$BUCKET/plain (MedSigLIP is gated; needs secret hf-token)"
  if ! g secrets describe hf-token >/dev/null 2>&1; then
    echo "  skipped: create the hf-token secret first (see header), then re-run: $0 weights"; return
  fi
  for sa_ in "$NUM-compute@developer.gserviceaccount.com" "$NUM@cloudbuild.gserviceaccount.com"; do
    g secrets add-iam-policy-binding hf-token --member "serviceAccount:$sa_" --role roles/secretmanager.secretAccessor >/dev/null 2>&1 || true
  done
  if ! gcloud storage ls "gs://$BUCKET/plain/medsiglip-448/config.json" >/dev/null 2>&1; then
    g builds submit --no-source --config "$ROOT/deploy/gcp/cloudbuild-weights.yaml" --region "$REGION" --substitutions "_BUCKET=$BUCKET"
  fi
  log "Google HeAR -> gs://$BUCKET/plain/hear-pytorch (gated: accept HAI-DEF terms for google/hear-pytorch first)"
  if gcloud storage ls "gs://$BUCKET/plain/hear-pytorch/config.json" >/dev/null 2>&1; then echo "  already present"
  else g builds submit --no-source --config "$ROOT/deploy/gcp/cloudbuild-hear.yaml" --region "$REGION" --substitutions "_BUCKET=$BUCKET"; fi
}

build() {
  log "Build images (Cloud Build, default machine)"
  g builds submit "$ROOT" --config "$ROOT/deploy/gcp/cloudbuild-api.yaml" --region "$REGION" --substitutions "_IMAGE=$AR/api:latest"
  g builds submit "$ROOT/web" --tag "$AR/web:latest" --region "$REGION"
  g builds submit "$ROOT/infra/orthanc" --tag "$AR/orthanc:latest" --region "$REGION"
  g builds submit "$ROOT/infra/medgemma" --tag "$AR/medgemma:latest" --region "$REGION"
  g builds submit "$ROOT/infra/medgemma-gpu" --tag "$AR/medgemma-gpu:latest" --region "$REGION"
}

deploy() {
  local common="--region $REGION --min-instances 0 --max-instances 1 $LABELS --execution-environment gen2"

  log "radai-orthanc (scales to zero; DICOM stored in Cloud SQL)"
  # Readers reach OHIF through the web app at /orthanc/ohif/ (IAP sign-in), not at Orthanc's own /ohif/: OHIF's
  # router must know that path (OHIF.RouterBasename), or it matches no route and never loads the study.
  g run deploy radai-orthanc --image "$AR/orthanc:latest" $common --service-account "$(sa orthanc)" \
    --no-allow-unauthenticated --port 8042 --cpu 1 --memory 2Gi --cpu-throttling \
    --add-cloudsql-instances "$CONN" \
    --set-env-vars "^@^ORTHANC__NAME=CAREPLIX-RADAI@ORTHANC__AUTHENTICATION_ENABLED=true@ORTHANC__STABLE_AGE=10@DICOM_WEB_PLUGIN_ENABLED=true@OHIF_PLUGIN_ENABLED=true@ORTHANC__OHIF__DATA_SOURCE=dicom-web@ORTHANC__OHIF__ROUTER_BASENAME=/orthanc/ohif/@ORTHANC__OHIF__USER_CONFIGURATION=/etc/orthanc/ohif-radai.js@POSTGRESQL_PLUGIN_ENABLED=true@ORTHANC__POSTGRESQL__HOST=/cloudsql/$CONN@ORTHANC__POSTGRESQL__DATABASE=radai_orthanc@ORTHANC__POSTGRESQL__USERNAME=radai@ORTHANC__POSTGRESQL__ENABLE_STORAGE=true@ORTHANC__POSTGRESQL__INDEX_CONNECTIONS_COUNT=1@ORTHANC__LUA_SCRIPTS=[\"/scripts/radai.lua\"]@RADAI_WEBHOOK_URL=$API/api/orthanc/stable-study@RADAI_WEBHOOK_AUDIENCE=$API" \
    --set-secrets "ORTHANC__REGISTERED_USERS=radai-orthanc-users:latest,ORTHANC__POSTGRESQL__PASSWORD=radai-db-password:latest,RADAI_WEBHOOK_TOKEN=radai-webhook-token:latest"

  log "radai-medgemma (llama.cpp router on CPU: MedGemma 2 26B, 2 E4B, 1.5; scales to zero)"
  g run deploy radai-medgemma --image "$AR/medgemma:latest" $common --service-account "$(sa medgemma)" \
    --no-allow-unauthenticated --port 8080 --cpu 8 --memory 32Gi --cpu-throttling --concurrency 4 --timeout 900 \
    --set-env-vars "LLAMA_CACHE=/tmp/llama-cache" \
    --startup-probe "tcpSocket.port=8080,initialDelaySeconds=5,periodSeconds=10,failureThreshold=30,timeoutSeconds=5" \
    --add-volume "name=models,type=cloud-storage,bucket=$BUCKET,readonly=true" --add-volume-mount "volume=models,mount-path=/models" \
    --args="--models-dir,/models/medgemma,--models-max,2,--host,0.0.0.0,--port,8080,-c,8192,-np,1,-t,8,--load-mode,none"

  if [ "$MG_GPU" = 1 ]; then
    log "radai-medgemma-gpu (llama.cpp router on an NVIDIA L4: MedGemma 2 26B drafts; scales to zero)"
    g run deploy radai-medgemma-gpu --image "$AR/medgemma-gpu:latest" $common --service-account "$(sa medgemma)" \
      --no-allow-unauthenticated --port 8080 --cpu 8 --memory 32Gi --gpu 1 --gpu-type nvidia-l4 --no-gpu-zonal-redundancy \
      --no-cpu-throttling --cpu-boost --concurrency 4 --timeout 900 \
      --set-env-vars "LLAMA_CACHE=/tmp/llama-cache" \
      --startup-probe "tcpSocket.port=8080,initialDelaySeconds=5,periodSeconds=10,failureThreshold=30,timeoutSeconds=5" \
      --add-volume "name=models,type=cloud-storage,bucket=$BUCKET,readonly=true" --add-volume-mount "volume=models,mount-path=/models" \
      --args="--models-dir,/models/medgemma,--models-max,1,--host,0.0.0.0,--port,8080,-c,8192,-np,2,-ngl,99,--load-mode,none"
  fi

  log "radai-api (CPU; CarePlix Engine with MedSigLIP + TB head; Gemini via Vertex AI)"
  # keep the CT service link across redeploys (set-env-vars replaces every variable)
  local ctenv=""; local cturl; cturl=$(g run services describe radai-ct --region "$REGION" --format='value(status.url)' 2>/dev/null || true)
  [ -n "$cturl" ] && ctenv="@CT_URL=$cturl@CT_AUTH=google@CT_SOURCE=pacs@CT_TIMEOUT_S=3500"
  g run deploy radai-api --image "$AR/api:latest" $common --service-account "$(sa api)" \
    --no-allow-unauthenticated --cpu 8 --memory 16Gi --no-cpu-throttling --cpu-boost --concurrency 8 --timeout 3600 \
    --add-cloudsql-instances "$CONN" \
    --add-volume "name=models,type=cloud-storage,bucket=$BUCKET,readonly=true" --add-volume-mount "volume=models,mount-path=/models" \
    --set-env-vars "^@^RADAI_MODELS=medsiglip,raddino,xrv,xraydar,tb,medgemma,gemini,hear@HEAR_ID=/models/plain/hear-pytorch@XRAYDAR_ID=/models/plain/xraydar-cv@FRACTURE_YOLO=/models/plain/fracture-yolov8/best.pt@FRACTURE_HEAD=medsiglip@YOLO_CONFIG_DIR=/tmp/ultralytics@ENGINE_MODE=research@AUDIENCE=${AUDIENCE:-customer}@INTERNAL_DOMAINS=careplix.com@ORTHANC_URL=$ORTHANC@ORTHANC_AUTH=google@ORTHANC_PUBLIC_URL=$WEB/orthanc@MEDGEMMA_URL=$MGURL/v1@MEDGEMMA_AUTH=google@MEDGEMMA_MODEL=$MG_DRAFT@MEDGEMMA_READERS=$MG_READERS@MEDGEMMA_TIMEOUT_S=600@GOOGLE_GENAI_USE_VERTEXAI=true@GOOGLE_CLOUD_PROJECT=$PROJECT@GOOGLE_CLOUD_LOCATION=$REGION@GEMINI_MODEL=$GEMINI_MODEL@GEMINI_LOCATION=us@MEDSIGLIP_ID=/models/plain/medsiglip-448@RADDINO_ID=/models/plain/rad-dino@HF_HUB_OFFLINE=1@DB_POOL_SIZE=2@ARTIFACTS_DIR=/models/artifacts@ACCURACY_PATH=/models/artifacts/accuracy.json@CORS_ORIGINS=$WEB@SELF_URL=$API@SELF_AUTH=google$ctenv" \
    --set-secrets "DATABASE_URL=radai-database-url:latest,ORTHANC_PASSWORD=radai-orthanc-password:latest,WEBHOOK_TOKEN=radai-webhook-token:latest"

  log "radai-web (IAP: Google sign-in for $IAP_MEMBERS)"
  g run deploy radai-web --image "$AR/web:latest" $common --service-account "$(sa web)" \
    --no-allow-unauthenticated --iap --cpu 1 --memory 512Mi \
    --set-env-vars "API_URL=$API,API_AUTH=google,ORTHANC_URL=$ORTHANC,ORTHANC_AUTH=google,ORTHANC_USER=radai" \
    --set-secrets "ORTHANC_PASSWORD=radai-orthanc-password:latest"

  log "Service-to-service IAM"
  inv() { g run services add-iam-policy-binding "$1" --region "$REGION" --member "$2" --role roles/run.invoker >/dev/null; }
  inv radai-api "serviceAccount:$(sa web)"
  inv radai-api "serviceAccount:$(sa api)"   # analyses run inside a request the API sends to itself
  inv radai-api "serviceAccount:$(sa orthanc)"
  inv radai-orthanc "serviceAccount:$(sa api)"
  inv radai-orthanc "serviceAccount:$(sa web)"
  inv radai-medgemma "serviceAccount:$(sa api)"
  [ "$MG_GPU" = 1 ] && inv radai-medgemma-gpu "serviceAccount:$(sa api)"
  g beta services identity create --service iap.googleapis.com >/dev/null 2>&1 || true
  inv radai-web "serviceAccount:service-$NUM@gcp-sa-iap.iam.gserviceaccount.com"
  g iap web add-iam-policy-binding --resource-type cloud-run --service radai-web --region "$REGION" \
    --member "$IAP_MEMBERS" --role roles/iap.httpsResourceAccessor >/dev/null
  log "Done. Open $WEB (Google sign-in required for $IAP_MEMBERS)"
}

data() {
  log "Upload the TB evaluation data + caches to gs://$BUCKET/data (private; NIH terms: within CarePlix only)"
  gcloud storage rsync -r "$ROOT/data/tb" "gs://$BUCKET/data/tb" --exclude='.*\.DS_Store$'
  gcloud storage rsync -r "$ROOT/data/eval" "gs://$BUCKET/data/eval"
  gcloud storage rsync -r "$ROOT/training/tb/artifacts" "gs://$BUCKET/artifacts"
  gcloud storage cp "$ROOT/training/eval/accuracy.json" "gs://$BUCKET/artifacts/accuracy.json"
}

job() {
  log "radai-train: training + evaluation as a Cloud Run Job (CPU; pay per run)"
  g run jobs deploy radai-train --image "$AR/api:latest" --region "$REGION" --service-account "$(sa train)" $LABELS \
    --cpu 8 --memory 16Gi --task-timeout 3h --max-retries 0 --execution-environment gen2 \
    --add-volume "name=models,type=cloud-storage,bucket=$BUCKET" --add-volume-mount "volume=models,mount-path=/models" \
    --command sh --args /app/training/cloud_job.sh \
    --set-env-vars "^@^GOOGLE_GENAI_USE_VERTEXAI=true@GOOGLE_CLOUD_PROJECT=$PROJECT@GEMINI_MODEL=$GEMINI_MODEL@GEMINI_LOCATION=us@MEDGEMMA_URL=$MGURL/v1@MEDGEMMA_AUTH=google@OMP_NUM_THREADS=8@MEDSIGLIP_ID=/models/plain/medsiglip-448@RADDINO_ID=/models/plain/rad-dino@HEAR_ID=/models/plain/hear-pytorch"
  if g secrets describe synapse-token >/dev/null 2>&1; then  # CODA TB cough data (see training/cough/download_coda.py)
    g secrets add-iam-policy-binding synapse-token --member "serviceAccount:$(sa train)" --role roles/secretmanager.secretAccessor >/dev/null
    g run jobs update radai-train --region "$REGION" --update-secrets "SYNAPSE_AUTH_TOKEN=synapse-token:latest" >/dev/null
  fi
  g run services add-iam-policy-binding radai-medgemma --region "$REGION" --member "serviceAccount:$(sa train)" --role roles/run.invoker >/dev/null
  [ "$MG_GPU" = 1 ] && g run services add-iam-policy-binding radai-medgemma-gpu --region "$REGION" --member "serviceAccount:$(sa train)" --role roles/run.invoker >/dev/null
  echo "  run: gcloud run jobs execute radai-train --region $REGION --project $PROJECT [--update-env-vars STEPS=...]"
}

ct() {
  log "radai-ct: head CT + chest CT models (CPU, 8 vCPU / 32 GiB, scales to zero)"
  g builds submit "$ROOT/ct" --tag "$AR/ct:latest" --region "$REGION"
  g run deploy radai-ct --image "$AR/ct:latest" --region "$REGION" --service-account "$(sa api)" $LABELS \
    --no-allow-unauthenticated --cpu 8 --memory 32Gi --cpu-boost --min-instances 0 --max-instances 1 \
    --concurrency 1 --timeout 3600 --execution-environment gen2 \
    --add-volume "name=models,type=cloud-storage,bucket=$BUCKET,readonly=true" --add-volume-mount "volume=models,mount-path=/models" \
    --set-env-vars "^@^OMP_NUM_THREADS=8@HF_HUB_OFFLINE=1@ICH_MODEL_DIR=/models/plain/ct-head-hemorrhage-detection/21d5a897c690ecd5da75fca444cbf0c73646a1dc@HEAD_BLEED_VOLUME=off@CHEST_NODULE_BUNDLE=/models/plain/lung_nodule_ct_detection@SYBIL_CACHE=/models/plain/sybil@AICAC_WEIGHTS=/models/plain/ai-cac/ai_cac_v1.0.0_model_only.pt@TOTALSEG_HOME_DIR=/tmp/totalseg@TORCH_HOME=/tmp/torch@ORTHANC_URL=$ORTHANC@ORTHANC_USER=radai@ORTHANC_AUTH=google" \
    --set-secrets "ORTHANC_PASSWORD=radai-orthanc-password:latest"
  g run services add-iam-policy-binding radai-ct --region "$REGION" --member "serviceAccount:$(sa api)" --role roles/run.invoker >/dev/null
  local url; url=$(g run services describe radai-ct --region "$REGION" --format='value(status.url)')
  # a cold chest CT (lung mask, nodules, Sybil ensemble, AI-CAC) on 8 CPUs takes over 15 minutes: allow up to an hour
  g run services update radai-api --region "$REGION" --update-env-vars "CT_URL=$url,CT_AUTH=google,CT_SOURCE=pacs,CT_TIMEOUT_S=3500" >/dev/null
  echo "  radai-api now sends head and chest CT studies to $url"
}

warm() {
  log "Warm for a demo: keep the API and MedGemma loaded (CPU: about \$0.75/hour; GPU: about \$2/hour). Run '$0 cool' after."
  g run services update radai-api --region "$REGION" --min-instances 1
  if [ "$MG_GPU" = 1 ]; then g run services update radai-medgemma-gpu --region "$REGION" --min-instances 1
  else g run services update radai-medgemma --region "$REGION" --min-instances 1; fi
  # pre-load the drafting model so the first report does not wait for it
  TOKEN=$(gcloud auth print-identity-token)
  curl -s -m 900 -o /dev/null -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" "$MGURL/v1/chat/completions" \
    -d "{\"model\":\"$MG_DRAFT\",\"max_tokens\":1,\"messages\":[{\"role\":\"user\",\"content\":\"ok\"}]}" || true
  curl -s -m 300 -o /dev/null -H "Authorization: Bearer $TOKEN" "$API/api/status" || true
}

cool() {
  log "Cool: back to scale-to-zero (no idle cost)"
  g run services update radai-api --region "$REGION" --min-instances 0
  g run services update radai-medgemma --region "$REGION" --min-instances 0
  g run services update radai-medgemma-gpu --region "$REGION" --min-instances 0 2>/dev/null || true
}

case "$STEP" in
  foundation) foundation ;;
  budget) budget ;;
  weights) weights ;;
  build) build ;;
  data) data ;;
  warm) warm ;;
  cool) cool ;;
  job) job ;;
  ct) ct ;;
  deploy) deploy ;;
  all) foundation; weights; build; deploy; data; job ;;
  *) echo "usage: $0 [foundation|budget|weights|build|deploy|data|job|ct|warm|cool|all]"; exit 2 ;;
esac
