#!/bin/sh
# radai-ct entrypoint. Model weights come read-only from the models bucket mounted at /models.
# TotalSegmentator writes config.json into its home, so its weights (lung lobes for chest CT, Task150 bleed volume
# for head CT) are copied into a writable home first. Sybil builds r3d_18(pretrained=True) before loading its own
# checkpoint, so torchvision must find the Kinetics weights in TORCH_HOME instead of downloading them.
set -e
TS="${TOTALSEG_HOME_DIR:-/tmp/totalseg}"
mkdir -p "$TS/nnunet/results" "${TORCH_HOME:-/tmp/torch}/hub/checkpoints"
for src in /models/plain/totalsegmentator-total-fast /models/plain/totalsegmentator-cerebral_bleed/v2.18.0; do
  if [ -d "$src/nnunet/results" ]; then cp -rn "$src/nnunet/results/." "$TS/nnunet/results/"; fi
done
if [ -f /models/plain/totalsegmentator-total-fast/config.json ] && [ ! -f "$TS/config.json" ]; then
  cp /models/plain/totalsegmentator-total-fast/config.json "$TS/"
fi
R3D=/models/plain/sybil/torch_hub/r3d_18-b3b3357e.pth
if [ -f "$R3D" ]; then cp -n "$R3D" "${TORCH_HOME:-/tmp/torch}/hub/checkpoints/"; fi
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}" --workers 1
