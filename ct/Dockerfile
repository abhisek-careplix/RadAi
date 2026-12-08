# CarePlix CT service (Cloud Run `radai-ct`), CPU build. Build context: radai/ct
#   gcloud builds submit radai/ct --tag <region>-docker.pkg.dev/<project>/radai/ct:latest
# Model weights come from the models bucket mounted at /models (see deploy/gcp/deploy.sh `ct` step and start.sh).
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 UV_SYSTEM_PYTHON=1 HF_HOME=/tmp/hf HF_HUB_OFFLINE=1 \
    TOTALSEG_HOME_DIR=/tmp/totalseg TORCH_HOME=/tmp/torch OMP_NUM_THREADS=8 \
    UV_INDEX_STRATEGY=unsafe-best-match UV_EXTRA_INDEX_URL=https://download.pytorch.org/whl/cpu
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 git && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.30 /uv /usr/local/bin/uv
# CPU PyTorch first so nothing below pulls the CUDA wheels
RUN uv pip install torch==2.6.0 torchvision==0.21.0 --index-url https://download.pytorch.org/whl/cpu
COPY pyproject.toml requirements-service.txt /app/
RUN cd /app && uv pip install -r pyproject.toml -r requirements-service.txt torch==2.6.0 torchvision==0.21.0 && \
    uv pip install --no-deps "sybil @ git+https://github.com/reginabarzilaygroup/Sybil.git@d9fc81b93c1c6239a570c1c570c1f2a2e6266a4a" && \
    python -c "import torch, monai, timm, totalsegmentator, sybil, skp; print('torch', torch.__version__, 'cuda', torch.version.cuda)"
COPY start.sh /app/start.sh
COPY app /app/app
WORKDIR /app
EXPOSE 8080
CMD ["/app/start.sh"]
