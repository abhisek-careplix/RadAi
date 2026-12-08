#!/usr/bin/env bash
# Share careplix-woundos's NVIDIA L4 (Cloud Run, europe-west1) between WoundOS and RadAI.
#
#   gpu_switch.sh status    who holds the GPU, and the project's L4 quota
#   gpu_switch.sh radai     RadAI gets the GPU: woundos-worker runs on CPU, radai-medgemma-gpu is deployed
#   gpu_switch.sh woundos   WoundOS gets it back: radai-medgemma-gpu is deleted, woundos-worker restored from backup
#   gpu_switch.sh both      quota of 2 granted: both keep a GPU
#
# RadAI's API falls back to CPU MedGemma (careplix-labs) whenever the GPU service is absent: set MEDGEMMA_URL with
# `gpu_switch.sh radai|woundos`, which updates radai-api and the radai-train job accordingly.
# Backup of woundos-worker taken 2026-12-08 before the first switch:
#   gs://careplix-labs-radai-models/backups/woundos-worker-2026-12-08.yaml
set -euo pipefail

WP=careplix-woundos; WR=europe-west1; WNUM=333499614175
LP=careplix-labs; LR=us-central1; LNUM=456596006316
AR="$LR-docker.pkg.dev/$LP/radai"
BUCKET=careplix-woundos-radai-medgemma-eu
GPU_URL="https://radai-medgemma-gpu-$WNUM.$WR.run.app"
CPU_URL="https://radai-medgemma-$LNUM.$LR.run.app"
BACKUP=gs://careplix-labs-radai-models/backups/woundos-worker-2026-12-08.yaml
log() { printf '\n\033[1m== %s\033[0m\n' "$*"; }

point_radai() {  # point_radai <url> <draft model>
  gcloud run services update radai-api --project $LP --region $LR --quiet \
    --update-env-vars "MEDGEMMA_URL=$1/v1,MEDGEMMA_MODEL=$2" >/dev/null
  gcloud run jobs update radai-train --project $LP --region $LR --quiet --update-env-vars "MEDGEMMA_URL=$1/v1" >/dev/null
  echo "  radai-api now drafts with $2 at $1"
}

deploy_radai_gpu() {
  log "radai-medgemma-gpu in $WP ($WR): MedGemma 2 26B / E4B / 1.5 on an NVIDIA L4, scales to zero"
  gcloud run deploy radai-medgemma-gpu --project $WP --region $WR --quiet --image "$AR/medgemma-gpu:latest" \
    --service-account "radai-medgemma-gpu@$WP.iam.gserviceaccount.com" --no-allow-unauthenticated \
    --port 8080 --cpu 8 --memory 32Gi --gpu 1 --gpu-type nvidia-l4 --no-gpu-zonal-redundancy \
    --no-cpu-throttling --cpu-boost --min-instances 0 --max-instances 1 --concurrency 4 --timeout 900 \
    --execution-environment gen2 --labels app=radai,env=sandbox,owner=radai \
    --set-env-vars LLAMA_CACHE=/tmp/llama-cache \
    --startup-probe "tcpSocket.port=8080,initialDelaySeconds=5,periodSeconds=10,failureThreshold=30,timeoutSeconds=5" \
    --add-volume "name=models,type=cloud-storage,bucket=$BUCKET,readonly=true" \
    --add-volume-mount "volume=models,mount-path=/models" \
    --args="--models-dir,/models/medgemma,--models-max,1,--host,0.0.0.0,--port,8080,-c,8192,-np,2,-ngl,99,--load-mode,none"
  for m in radai-api radai-train; do
    gcloud run services add-iam-policy-binding radai-medgemma-gpu --project $WP --region $WR --quiet \
      --member "serviceAccount:$m@$LP.iam.gserviceaccount.com" --role roles/run.invoker >/dev/null
  done
}

woundos_gpu() {  # woundos_gpu 0|1
  gcloud run services update woundos-worker --project $WP --region $WR --quiet --gpu "$1" \
    $( [ "$1" = 1 ] && echo "--gpu-type nvidia-l4 --no-gpu-zonal-redundancy" ) >/dev/null
  echo "  woundos-worker GPU = $1"
}

case "${1:-status}" in
  status)
    log "GPU holders in $WP"
    for s in woundos-worker radai-medgemma-gpu; do
      printf "  %-20s " $s
      gcloud run services describe $s --project $WP --region $WR \
        --format='value(spec.template.spec.containers[0].resources.limits)' 2>/dev/null || echo "not deployed"
    done
    gcloud beta quotas info describe NvidiaL4GpuAllocNoZonalRedundancyPerProjectRegion --service=run.googleapis.com \
      --project=$WP --billing-project=$LP --format=json 2>/dev/null | python3 -c "
import sys,json
for d in json.load(sys.stdin).get('dimensionsInfos',[]):
    if d.get('dimensions',{}).get('region')=='$WR': print('  L4 quota ($WR):', d.get('details',{}).get('value'))" ;;
  radai)
    log "Give the L4 to RadAI"; woundos_gpu 0; deploy_radai_gpu; point_radai "$GPU_URL" medgemma-2-26b ;;
  woundos)
    log "Give the L4 back to WoundOS"
    point_radai "$CPU_URL" medgemma-2-e4b
    gcloud run services delete radai-medgemma-gpu --project $WP --region $WR --quiet 2>/dev/null || true
    gcloud storage cp "$BACKUP" /tmp/woundos-worker.yaml >/dev/null
    gcloud run services replace /tmp/woundos-worker.yaml --project $WP --region $WR --quiet >/dev/null
    echo "  woundos-worker restored from $BACKUP" ;;
  both)
    log "Quota of 2: both keep a GPU"; woundos_gpu 1; deploy_radai_gpu; point_radai "$GPU_URL" medgemma-2-26b ;;
  *) echo "usage: $0 [status|radai|woundos|both]"; exit 2 ;;
esac
