# RadAI API for Cloud Run with an NVIDIA GPU. Build context: radai/
#   gcloud builds submit radai --config radai/deploy/gcp/cloudbuild-api.yaml
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 UV_SYSTEM_PYTHON=1 \
    HF_HOME=/models/hf TORCHXRAYVISION_HOME=/opt/xrv
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.30 /uv /usr/local/bin/uv

# CUDA build of PyTorch (the driver comes from Cloud Run's GPU runtime)
RUN uv pip install torch torchvision --index-url https://download.pytorch.org/whl/cu128
COPY api/pyproject.toml /app/api/pyproject.toml
RUN cd /app/api && uv pip install -r pyproject.toml --extra models

# Ungated small weights baked into the image (TorchXRayVision DenseNet, RAD-DINO);
# gated MedSigLIP is read from the models bucket mounted at /models.
RUN python -c "import torchxrayvision as x; x.models.DenseNet(weights='densenet121-res224-all')" \
 && HF_HOME=/opt/hf python -c "from transformers import AutoModel, AutoImageProcessor as P; P.from_pretrained('microsoft/rad-dino'); AutoModel.from_pretrained('microsoft/rad-dino')"
ENV RADAI_BAKED_HF=/opt/hf

COPY api/app /app/api/app
COPY training/tb/artifacts /app/training/tb/artifacts
COPY training/eval/accuracy.json /app/training/eval/accuracy.json
COPY api/start.sh /app/api/start.sh
WORKDIR /app/api
EXPOSE 8080
CMD ["sh", "start.sh"]
