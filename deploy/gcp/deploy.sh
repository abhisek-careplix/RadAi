#!/usr/bin/env bash
# CarePlix RadAI → Google Cloud (sandbox). Idempotent: re-run to update.
#
#   radai-web       Cloud Run (Next.js)             public entry, protected by IAP (Google sign-in)
#   radai-api       Cloud Run + NVIDIA L4           XRV, RAD-DINO, MedSigLIP, TB head; Gemini via Vertex AI
#   radai-medgemma  Cloud Run + NVIDIA RTX PRO 6000 vLLM serving MedGemma 2 26B-A4B (bf16)
#   radai-orthanc   Cloud Run                       Orthanc PACS + OHIF + DICOMweb, files stored in Cloud SQL
#   radai-pg        Cloud SQL PostgreSQL 16         RadAI tables + Orthanc index/storage
#   gs://<project>-radai-models                     MedGemma + MedSigLIP weights, mounted read-only
#
# Everything except radai-web is private (Cloud Run IAM); services call each other with Google ID tokens.
# Prerequisites (run yourself): gcloud auth login; a Hugging Face token with the HAI-DEF terms accepted on
# google/medgemma-2-26B-A4B-it and google/medsiglip-448, stored once with:
#   printf %s "hf_..." | gcloud secrets create hf-token --data-file=- --project careplix-labs
set -euo pipefail

PROJECT=${PROJECT:-careplix-labs}
REGION=${REGION:-us-central1}
IAP_MEMBERS=${IAP_MEMBERS:-domain:careplix.com}          # who may open the web app
MEDGEMMA_HF=${MEDGEMMA_HF:-google/medgemma-2-26B-A4B-it}
MEDGEMMA_NAME=${MEDGEMMA_NAME:-medgemma-2-26b}
MEDGEMMA_GPU=${MEDGEMMA_GPU:-nvidia-rtx-pro-6000}         # fallback: nvidia-l4 with MEDGEMMA_HF=google/medgemma-2-E4B-it
GEMINI_MODEL=${GEMINI_MODEL:-gemini-2.5-flash}
STEP=${1:-all}

ROOT=$(cd "$(dirname "$0")/../.." && pwd)                 # radai/
NUM=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
AR="$REGION-docker.pkg.dev/$PROJECT/radai"
BUCKET="$PROJECT-radai-models"
SQL="radai-pg"
CONN="$PROJECT:$REGION:$SQL"
url() { echo "https://$1-$NUM.$REGION.run.app"; }
WEB=$(url radai-web); API=$(url radai-api); ORTHANC=$(url radai-orthanc); MG=$(url radai-medgemma)
g() { gcloud --project "$PROJECT" --quiet "$@"; }
secret() {  # secret <name> <value-if-new>
  g secrets describe "$1" >/dev/null 2>&1 || printf %s "$2" | g secrets create "$1" --data-file=- --replication-policy=automatic >/dev/null
}
sa() { echo "radai-$1@$PROJECT.iam.gserviceaccount.com"; }
log() { printf '\n\033[1m== %s\033[0m\n' "$*"; }

foundation() {
  log "APIs"
  g services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
    sqladmin.googleapis.com secretmanager.googleapis.com aiplatform.googleapis.com storage.googleapis.com \
    iap.googleapis.com
  log "Artifact Registry, bucket, service accounts"
  g artifacts repositories describe radai --location "$REGION" >/dev/null 2>&1 ||
    g artifacts repositories create radai --repository-format=docker --location "$REGION"
  g storage buckets describe "gs://$BUCKET" >/dev/null 2>&1 ||
    g storage buckets create "gs://$BUCKET" --location "$REGION" --uniform-bucket-level-access
  for s in web api orthanc medgemma; do
    g iam service-accounts describe "$(sa $s)" >/dev/null 2>&1 ||
      g iam service-accounts create "radai-$s" --display-name "RadAI $s"
  done
  g projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$(sa api)" --role roles/aiplatform.user --condition=None >/dev/null
  for s in api orthanc; do
    g projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$(sa $s)" --role roles/cloudsql.client --condition=None >/dev/null
  done
  for s in api medgemma; do
    g storage buckets add-iam-policy-binding "gs://$BUCKET" --member "serviceAccount:$(sa $s)" --role roles/storage.objectViewer >/dev/null
  done

  log "Cloud SQL (PostgreSQL 16)"
  if ! g sql instances describe "$SQL" >/dev/null 2>&1; then
    g sql instances create "$SQL" --database-version POSTGRES_16 --region "$REGION" --edition ENTERPRISE \
      --tier db-custom-1-3840 --storage-size 20 --storage-auto-increase --backup-start-time 03:00
  fi
  DBPW=$(openssl rand -hex 18)
  if ! g secrets describe radai-database-url >/dev/null 2>&1; then
    g sql users create radai --instance "$SQL" --password "$DBPW" >/dev/null 2>&1 || g sql users set-password radai --instance "$SQL" --password "$DBPW"
    secret radai-db-password "$DBPW"
    secret radai-database-url "postgresql+psycopg://radai:$DBPW@/radai?host=/cloudsql/$CONN"
  fi
  for db in radai orthanc; do g sql databases describe "$db" --instance "$SQL" >/dev/null 2>&1 || g sql databases create "$db" --instance "$SQL"; done

  log "Secrets"
  OPW=$(openssl rand -hex 16)
  secret radai-orthanc-password "$OPW"
  OPW=$(g secrets versions access latest --secret radai-orthanc-password)
  secret radai-orthanc-users "{\"radai\": \"$OPW\"}"
  secret radai-webhook-token "$(openssl rand -hex 24)"
  for s in api web; do
    for k in radai-orthanc-password radai-webhook-token radai-database-url; do
      g secrets add-iam-policy-binding "$k" --member "serviceAccount:$(sa $s)" --role roles/secretmanager.secretAccessor >/dev/null
    done
  done
  for k in radai-orthanc-users radai-webhook-token radai-db-password; do
    g secrets add-iam-policy-binding "$k" --member "serviceAccount:$(sa orthanc)" --role roles/secretmanager.secretAccessor >/dev/null
  done
}

weights() {
  log "Copy model weights to gs://$BUCKET (Cloud Build, one-off, ~55 GB)"
  g secrets describe hf-token >/dev/null 2>&1 || { echo "Missing secret hf-token (see header)"; exit 1; }
  NUM_SA="$NUM@cloudbuild.gserviceaccount.com"
  g secrets add-iam-policy-binding hf-token --member "serviceAccount:$NUM_SA" --role roles/secretmanager.secretAccessor >/dev/null || true
  g builds submit --no-source --config "$ROOT/deploy/gcp/cloudbuild-weights.yaml" --region "$REGION" \
    --substitutions "_BUCKET=$BUCKET,_MEDGEMMA=$MEDGEMMA_HF"
}

build() {
  log "Build images (Cloud Build)"
  g builds submit "$ROOT" --config "$ROOT/deploy/gcp/cloudbuild-api.yaml" --region "$REGION" --substitutions "_IMAGE=$AR/api:latest"
  g builds submit "$ROOT/web" --tag "$AR/web:latest" --region "$REGION"
  g builds submit "$ROOT/infra/orthanc" --tag "$AR/orthanc:latest" --region "$REGION"
}

deploy() {
  log "radai-orthanc"
  g run deploy radai-orthanc --image "$AR/orthanc:latest" --region "$REGION" --service-account "$(sa orthanc)" \
    --no-allow-unauthenticated --port 8042 --cpu 2 --memory 4Gi --min-instances 1 --max-instances 1 \
    --no-cpu-throttling --add-cloudsql-instances "$CONN" \
    --set-env-vars "^@^ORTHANC__NAME=CAREPLIX-RADAI@ORTHANC__AUTHENTICATION_ENABLED=true@ORTHANC__STABLE_AGE=10@DICOM_WEB_PLUGIN_ENABLED=true@OHIF_PLUGIN_ENABLED=true@ORTHANC__OHIF__DATA_SOURCE=dicom-web@POSTGRESQL_PLUGIN_ENABLED=true@ORTHANC__POSTGRESQL__HOST=/cloudsql/$CONN@ORTHANC__POSTGRESQL__DATABASE=orthanc@ORTHANC__POSTGRESQL__USERNAME=radai@ORTHANC__POSTGRESQL__ENABLE_STORAGE=true@ORTHANC__LUA_SCRIPTS=[\"/scripts/radai.lua\"]@RADAI_WEBHOOK_URL=$API/api/orthanc/stable-study@RADAI_WEBHOOK_AUDIENCE=$API" \
    --set-secrets "ORTHANC__REGISTERED_USERS=radai-orthanc-users:latest,ORTHANC__POSTGRESQL__PASSWORD=radai-db-password:latest,RADAI_WEBHOOK_TOKEN=radai-webhook-token:latest"

  log "radai-medgemma (vLLM · $MEDGEMMA_HF · $MEDGEMMA_GPU)"
  local cpu=20 mem=80Gi
  [ "$MEDGEMMA_GPU" = nvidia-l4 ] && cpu=8 mem=32Gi
  g run deploy radai-medgemma --image vllm/vllm-openai:latest --region "$REGION" --service-account "$(sa medgemma)" \
    --no-allow-unauthenticated --port 8080 --cpu "$cpu" --memory "$mem" --gpu 1 --gpu-type "$MEDGEMMA_GPU" \
    --no-gpu-zonal-redundancy --no-cpu-throttling --min-instances 0 --max-instances 1 --concurrency 8 --timeout 900 \
    --startup-probe "tcpSocket.port=8080,initialDelaySeconds=60,periodSeconds=20,failureThreshold=60,timeoutSeconds=10" \
    --add-volume "name=models,type=cloud-storage,bucket=$BUCKET,readonly=true" --add-volume-mount "volume=models,mount-path=/models" \
    --command vllm --args "serve,/models/weights/$(basename "$MEDGEMMA_HF"),--served-model-name,$MEDGEMMA_NAME,--port,8080,--max-model-len,8192,--limit-mm-per-prompt,{\"image\":1},--gpu-memory-utilization,0.90"

  log "radai-api (GPU: nvidia-l4)"
  g run deploy radai-api --image "$AR/api:latest" --region "$REGION" --service-account "$(sa api)" \
    --no-allow-unauthenticated --cpu 8 --memory 32Gi --gpu 1 --gpu-type nvidia-l4 --no-gpu-zonal-redundancy \
    --no-cpu-throttling --min-instances 0 --max-instances 1 --concurrency 8 --timeout 900 \
    --add-cloudsql-instances "$CONN" \
    --add-volume "name=models,type=cloud-storage,bucket=$BUCKET,readonly=true" --add-volume-mount "volume=models,mount-path=/models" \
    --set-env-vars "^@^RADAI_MODELS=xrv,raddino,medsiglip,tb,medgemma,gemini@ORTHANC_URL=$ORTHANC@ORTHANC_AUTH=google@ORTHANC_PUBLIC_URL=$WEB/orthanc@MEDGEMMA_URL=$MG/v1@MEDGEMMA_AUTH=google@MEDGEMMA_MODEL=$MEDGEMMA_NAME@MEDGEMMA_TIMEOUT_S=600@GOOGLE_GENAI_USE_VERTEXAI=true@GOOGLE_CLOUD_PROJECT=$PROJECT@GOOGLE_CLOUD_LOCATION=$REGION@GEMINI_MODEL=$GEMINI_MODEL@HF_HOME=/models/hf@HF_HUB_OFFLINE=1@CORS_ORIGINS=$WEB" \
    --set-secrets "DATABASE_URL=radai-database-url:latest,ORTHANC_PASSWORD=radai-orthanc-password:latest,WEBHOOK_TOKEN=radai-webhook-token:latest"

  log "radai-web (IAP)"
  g run deploy radai-web --image "$AR/web:latest" --region "$REGION" --service-account "$(sa web)" \
    --no-allow-unauthenticated --iap --cpu 1 --memory 1Gi --min-instances 0 --max-instances 3 \
    --set-env-vars "API_URL=$API,API_AUTH=google,ORTHANC_URL=$ORTHANC,ORTHANC_AUTH=google,ORTHANC_USER=radai" \
    --set-secrets "ORTHANC_PASSWORD=radai-orthanc-password:latest"

  log "Service-to-service IAM"
  inv() { g run services add-iam-policy-binding "$1" --region "$REGION" --member "$2" --role roles/run.invoker >/dev/null; }
  inv radai-api "serviceAccount:$(sa web)"
  inv radai-api "serviceAccount:$(sa orthanc)"
  inv radai-orthanc "serviceAccount:$(sa api)"
  inv radai-orthanc "serviceAccount:$(sa web)"
  inv radai-medgemma "serviceAccount:$(sa api)"
  inv radai-web "serviceAccount:service-$NUM@gcp-sa-iap.iam.gserviceaccount.com"
  g iap web add-iam-policy-binding --resource-type cloud-run --service radai-web --region "$REGION" \
    --member "$IAP_MEMBERS" --role roles/iap.httpsResourceAccessor >/dev/null
  log "Done. Open $WEB (Google sign-in required for $IAP_MEMBERS)"
}

case "$STEP" in
  foundation) foundation ;;
  weights) weights ;;
  build) build ;;
  deploy) deploy ;;
  all) foundation; weights; build; deploy ;;
  *) echo "usage: $0 [foundation|weights|build|deploy|all]"; exit 2 ;;
esac
