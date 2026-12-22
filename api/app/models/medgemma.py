"""MedGemma 2 drafts the radiology report from VERIFIED findings only.

The CarePlix engine decides what is verified (gate-passing models, quality check, TB decision, evidence
location). MedGemma turns that into readable report language and a plain-language summary; it is told not
to add diagnoses, and the engine's post-check flags any statement the verified list does not support.

Served by any OpenAI-compatible endpoint: llama.cpp (GGUF) on a Mac, vLLM (bf16) on a Cloud Run GPU.
"""
from __future__ import annotations

import json
import re

import httpx
from PIL import Image

from ..config import get_settings
from ..imaging import data_uri

PROMPT = """You are drafting a chest radiograph report for a radiologist to review and sign.

Write the report ONLY from the verified findings below. You may describe how the image was taken (projection,
quality), but you must not add any abnormality, diagnosis, or recommendation that is not in the verified list.
For TB, use tb_screening.statement word for word as the first impression point, and do not describe the TB
result any other way anywhere (never "indeterminate" unless that statement says so); never state that the
patient has TB.
Only the TB screen and the listed other_findings were assessed. Never describe, or call normal, clear, intact
or unremarkable, any structure: not the lungs, heart, mediastinum, hila, pleura, diaphragm, bones or soft
tissues. Never write "no <finding>" for anything that is not in the verified list. If nothing else was
flagged, say only that no other findings were flagged by the screening model and that the radiologist reviews
the whole film.
Each entry in other_findings is an AI screening flag awaiting radiologist confirmation: write "flagged by the
findings model" (and "a research-only model" when validated_for_clinical_use is false), never "there is
evidence of" or any wording that states the finding is present. Do not describe devices, lines, tubes or
anatomy beyond what the quality notes say.

Never name a model, a dataset, a vendor or a software product, and never mention scores, thresholds, operating points or validation: the radiologist signs this text as their own report.
Verified findings (from CarePlix's pipeline):
{verified}

Return JSON with:
- "findings": 2-5 short sentences for the FINDINGS section
- "impression": 1-3 short numbered points
- "patient_summary": 2-3 plain-language sentences for the patient, no jargon, no diagnosis
"""

SCHEMA = {
    "type": "object",
    "properties": {"findings": {"type": "string"}, "impression": {"type": "string"},
                   "patient_summary": {"type": "string"}},
    "required": ["findings", "impression", "patient_summary"],
}


def _headers() -> dict:
    s = get_settings()
    if s.medgemma_auth == "google":  # private Cloud Run vLLM service
        from ..gcp import audience, id_token

        return {"Authorization": f"Bearer {id_token(audience(s.medgemma_url))}"}
    return {"Authorization": f"Bearer {s.medgemma_api_key}"} if s.medgemma_api_key else {}


def health() -> dict:
    s = get_settings()
    r = httpx.get(s.medgemma_url.rstrip("/") + "/models", timeout=5, headers=_headers())
    r.raise_for_status()
    served = [m.get("id") for m in r.json().get("data", [])]
    if s.medgemma_model not in served:
        raise RuntimeError(f"endpoint serves {served}, expected {s.medgemma_model}")
    return {"models": served}


def draft_from_verified(im: Image.Image, verified: dict) -> dict:
    s = get_settings()
    body = {
        "model": s.medgemma_model,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": data_uri(im, 896, "JPEG")}},
            {"type": "text", "text": PROMPT.format(verified=json.dumps(verified, indent=1))},
        ]}],
        "temperature": 0.1,
        "max_tokens": 700,
        # Thinking mode was ~4x slower with no gain in our checks; llama.cpp and vLLM both honour this.
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema", "json_schema": {"name": "report", "schema": SCHEMA}},
    }
    r = httpx.post(s.medgemma_url.rstrip("/") + "/chat/completions", json=body, headers=_headers(),
                   timeout=s.medgemma_timeout_s)
    r.raise_for_status()
    j = r.json()
    text = j["choices"][0]["message"].get("content") or ""
    m = re.search(r"\{.*\}", text, re.S)
    out = json.loads(m.group(0) if m else text)
    return {"findings": str(out["findings"])[:4000], "impression": str(out["impression"])[:2000],
            "patient_summary": str(out["patient_summary"])[:1500], "model": j.get("model", s.medgemma_model)}


MODULE_PROMPT = """You are drafting a {exam} report for a radiologist to review and sign.
Write the report ONLY from the verified findings below. Do not add any abnormality, diagnosis, measurement or
recommendation that is not in the list. Flagged findings are AI screening flags awaiting radiologist
confirmation: describe them as "flagged by the screening model", never as confirmed diagnoses. Report
measurements exactly as given. If nothing is flagged, say that no screening flags were raised and that the
study still requires full radiologist review.
Only the findings listed (flagged or not flagged) were assessed. Never describe any other structure or finding,
and never call anything normal, intact, unremarkable or clear: say only which listed findings the screening
model did or did not flag.

Never name a model, a dataset, a vendor or a software product, and never mention scores, thresholds, operating points or validation: the radiologist signs this text as their own report.
Verified findings (from CarePlix's pipeline):
{verified}

Return JSON with:
- "findings": 2-6 short sentences for the FINDINGS section
- "impression": 1-3 short numbered points
- "patient_summary": 2-3 plain-language sentences for the patient, no jargon, no diagnosis
"""


def draft_module(exam: str, verified: dict, im: Image.Image | None = None) -> dict:
    """Report draft for bone X-ray, head CT and chest CT modules (image optional: CT is drafted from text)."""
    s = get_settings()
    content: list[dict] = []
    if im is not None:
        content.append({"type": "image_url", "image_url": {"url": data_uri(im, 896, "JPEG")}})
    content.append({"type": "text", "text": MODULE_PROMPT.format(exam=exam, verified=json.dumps(verified, indent=1))})
    body = {"model": s.medgemma_model, "messages": [{"role": "user", "content": content}], "temperature": 0.1,
            "max_tokens": 700, "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_schema", "json_schema": {"name": "report", "schema": SCHEMA}}}
    r = httpx.post(s.medgemma_url.rstrip("/") + "/chat/completions", json=body, headers=_headers(),
                   timeout=s.medgemma_timeout_s)
    r.raise_for_status()
    j = r.json()
    text = j["choices"][0]["message"].get("content") or ""
    m = re.search(r"\{.*\}", text, re.S)
    out = json.loads(m.group(0) if m else text)
    return {"findings": str(out["findings"])[:4000], "impression": str(out["impression"])[:2000],
            "patient_summary": str(out["patient_summary"])[:1500], "model": j.get("model", s.medgemma_model)}


# ---- Model panel: an independent TB read, asked exactly as in training/eval/evaluate.py ----

READ_QUESTION = (
    "You are screening chest radiographs for pulmonary tuberculosis. Look at this chest X-ray. "
    "Does it show radiographic features of pulmonary tuberculosis (active or prior), such as upper-zone "
    "opacities, cavitation, nodular or fibrotic change, hilar lymphadenopathy, pleural effusion or a miliary "
    "pattern? Give your likelihood that this patient has TB-related abnormality on this image."
)
READ_SCHEMA = {
    "type": "object",
    "properties": {"tb_likelihood": {"type": "integer", "minimum": 0, "maximum": 100},
                   "abnormal": {"type": "boolean"}, "key_finding": {"type": "string"}},
    "required": ["tb_likelihood", "abnormal", "key_finding"],
}


def read_tb(im: Image.Image, model: str) -> dict:
    """One reader's TB opinion. Research signal only: shown beside its measured accuracy, never used to decide."""
    s = get_settings()
    body = {
        "model": model, "temperature": 0, "max_tokens": 200,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema", "json_schema": {"name": "tb", "schema": READ_SCHEMA}},
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": data_uri(im, 896, "JPEG")}},
            {"type": "text", "text": READ_QUESTION + " Answer in JSON."}]}],
    }
    r = httpx.post(s.medgemma_url.rstrip("/") + "/chat/completions", json=body, headers=_headers(),
                   timeout=s.medgemma_timeout_s)
    r.raise_for_status()
    text = r.json()["choices"][0]["message"].get("content") or ""
    m = re.search(r"\{.*\}", text, re.S)
    j = json.loads(m.group(0) if m else text)
    return {"tb_likelihood": int(j["tb_likelihood"]), "abnormal": bool(j["abnormal"]),
            "key_finding": str(j.get("key_finding", ""))[:300], "model": model}
