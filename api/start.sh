#!/bin/sh
# Container entrypoint. RAD-DINO is baked into /opt/hf; MedSigLIP comes from the bucket at /models/hf.
# Link the baked model into the bucket-backed HF cache view when it is not there yet.
set -e
if [ -n "$RADAI_BAKED_HF" ] && [ -d "$RADAI_BAKED_HF/hub" ]; then
  mkdir -p /tmp/hf/hub
  for d in "$RADAI_BAKED_HF"/hub/models--* "$HF_HOME"/hub/models--*; do
    [ -e "$d" ] && ln -sfn "$d" "/tmp/hf/hub/$(basename "$d")"
  done
  export HF_HOME=/tmp/hf
fi
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}" --workers 1
