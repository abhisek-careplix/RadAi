# RadAI API for Cloud Run, CPU only (low-cost sandbox). Build context: radai/
# ffmpeg decodes cough recordings from any phone or browser (webm/opus, mp4/aac, wav).
# The same image runs the training/evaluation Cloud Run Job (training/cloud_job.sh).
#   gcloud builds submit radai --config radai/deploy/gcp/cloudbuild-api.yaml
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 UV_SYSTEM_PYTHON=1 HF_HOME=/models/hf
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 ffmpeg && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.30 /uv /usr/local/bin/uv

# CPU build of PyTorch keeps the image small and needs no GPU
RUN uv pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
COPY api/pyproject.toml /app/api/pyproject.toml
RUN cd /app/api && uv pip install -r pyproject.toml --extra models --extra training

COPY api/app /app/api/app
COPY registry /app/registry
COPY training /app/training
WORKDIR /app/api
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1"]
