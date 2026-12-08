#!/bin/sh
# Training + evaluation as a Cloud Run Job (radai-train), inside the API image.
# The private models bucket is mounted read-write at /models:
#   /models/data/tb        NIH Shenzhen + Montgomery images + manifest (+ cached features)
#   /models/data/eval      cached reader answers (Gemini, MedGemma) so reruns only fill gaps
#   /models/plain          MedSigLIP + RAD-DINO model folders (plain files)
#   /models/artifacts      TB heads, per-variant results, accuracy.json  <- the API reads these
#   /models/mlflow         MLflow store (SQLite + run artifacts), copied in and out (SQLite cannot live on FUSE)
#   /models/data/cough     CODA TB cough set + HeAR embeddings (needs SYNAPSE_AUTH_TOKEN from secret synapse-token)
# Env: STEPS (default "features,train,eval"; cough: "cough-data,cough-features,cough-train"), FEATURES, VARIANTS,
#      EVAL_ENGINES, MEDGEMMA_EVAL ("id:tag,id:tag").
set -eu
export RADAI_DATA_DIR=/models/data RADAI_ARTIFACTS_DIR=/models/artifacts
export RADAI_ACCURACY_PATH=/models/artifacts/accuracy.json RADAI_MLFLOW_DIR=/tmp/mlflow
export MLFLOW_DISABLE_AGENT_HINT=1 HF_HUB_OFFLINE=1
export MEDSIGLIP_ID=${MEDSIGLIP_ID:-/models/plain/medsiglip-448} RADDINO_ID=${RADDINO_ID:-/models/plain/rad-dino}
export HEAR_ID=${HEAR_ID:-/models/plain/hear-pytorch}
mkdir -p /models/artifacts /models/data/eval /tmp/mlflow
[ -f /models/mlflow/mlflow.db ] && cp /models/mlflow/mlflow.db /tmp/mlflow/ || true
[ -d /models/mlflow/mlruns ] && cp -R /models/mlflow/mlruns /tmp/mlflow/ || true
cd /app
STEPS=${STEPS:-features,train,eval}
case ",$STEPS," in *,features,*)
  echo "== features: ${FEATURES:-medsiglip}"
  python training/tb/extract_features.py --engines "${FEATURES:-medsiglip}" ;; esac
case ",$STEPS," in *,train,*)
  echo "== train: ${VARIANTS:-medsiglip,raddino,xrv}"
  python training/tb/train.py --variants "${VARIANTS:-medsiglip,raddino,xrv}" ;; esac
case ",$STEPS," in *,eval,*)
  echo "== eval: ${EVAL_ENGINES:-tb_head,xrv_abnormal,medsiglip,gemini}"
  python training/eval/evaluate.py --engines "${EVAL_ENGINES:-tb_head,xrv_abnormal,medsiglip,gemini}" --workers 3
  for pair in $(echo "${MEDGEMMA_EVAL:-}" | tr ',' ' '); do
    id=${pair%%:*}; tag=${pair#*:}
    echo "== eval MedGemma $id ($tag) via $MEDGEMMA_URL"
    python training/eval/evaluate.py --engines tb_head,xrv_abnormal,medsiglip,gemini,medgemma \
      --medgemma-url "$MEDGEMMA_URL" --medgemma-model "$id" --medgemma-tag "$tag" --medgemma-key google --workers 1
  done ;; esac
case ",$STEPS," in *,cough-data,*)
  echo "== cough data: CODA TB DREAM (Synapse)"
  python training/cough/download_coda.py ;; esac
case ",$STEPS," in *,cough-features,*)
  echo "== cough features: HeAR"
  python training/cough/extract_hear.py --max-per-person "${COUGHS_PER_PERSON:-30}" ;; esac
case ",$STEPS," in *,cough-train,*)
  echo "== cough train: ${COUGH_VARIANTS:-hear,hear-clinical,clinical}"
  python training/cough/train.py --variants "${COUGH_VARIANTS:-hear,hear-clinical,clinical}" ;; esac
mkdir -p /models/mlflow
cp /tmp/mlflow/mlflow.db /models/mlflow/mlflow.db 2>/dev/null || true
[ -d /tmp/mlflow/mlruns ] && cp -R /tmp/mlflow/mlruns /models/mlflow/ || true
echo "== done: artifacts in /models/artifacts"
