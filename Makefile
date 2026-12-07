.PHONY: setup infra infra-down medgemma api web tb-data tb-features tb-train eval mlflow test lint deploy

PY := api/.venv/bin/python

setup:
	cd api && uv sync --extra models --extra training --python 3.12
	cd web && npm install

infra:
	cd infra && docker compose --env-file ../.env up -d

infra-down:
	cd infra && docker compose down

# MedGemma 2 E4B (4-bit GGUF) with its vision projector, OpenAI-compatible API on :8095
medgemma:
	llama-server -hf ggml-org/medgemma-2-E4B-it-GGUF:Q4_K_M \
	  --mmproj-url https://huggingface.co/ggml-org/medgemma-2-E4B-it-GGUF/resolve/main/mmproj-medgemma-2-E4B-it-BF16.gguf \
	  --host 127.0.0.1 --port 8095 -c 8192 -ngl 99 -np 1 --alias medgemma-2-e4b

api:
	cd api && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

web:
	cd web && npm run dev -- --port 3000

tb-data:
	$(PY) -I training/tb/download_data.py --concurrency 24

tb-features:
	$(PY) training/tb/extract_features.py --engines medsiglip,raddino,xrv

tb-train:
	MLFLOW_DISABLE_AGENT_HINT=1 $(PY) training/tb/train.py

eval:
	$(PY) training/eval/evaluate.py --engines tb_head,xrv_abnormal,medsiglip,medgemma,gemini

mlflow:
	cd api && uv run --extra training --with mlflow mlflow ui --backend-store-uri sqlite:///../data/mlflow.db --port 5001

test:
	cd api && .venv/bin/python -m pytest -q

lint:
	cd api && .venv/bin/ruff check app ../training
	cd web && npx tsc --noEmit && npx eslint app components lib

deploy:
	deploy/gcp/deploy.sh all
