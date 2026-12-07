"""Google Gemini as an INDEPENDENT reader: image quality / projection check and a second opinion on TB.

Gemini sees only the image, never the other engines' outputs, so its read is independent. The CarePlix
engine uses it to gate image quality and to escalate (never downgrade) when it disagrees with the TB model.
Uses an API key locally, or Vertex AI with the service account on Google Cloud.
"""
from __future__ import annotations

import io
from functools import lru_cache
from typing import Literal

from PIL import Image
from pydantic import BaseModel, Field

from ..config import get_settings


class IndependentRead(BaseModel):
    is_chest_xray: bool
    projection: Literal["PA", "AP", "lateral", "unknown", "not a chest x-ray"]
    image_quality: Literal["adequate", "limited", "non-diagnostic"]
    quality_notes: str = Field(description="Rotation, inspiration, exposure, cropping, artefacts, burned-in text")
    tb_likelihood: int = Field(ge=0, le=100, description="Likelihood of TB-related abnormality on this image")
    abnormal: bool
    observed_findings: list[str] = Field(description="Short names of abnormalities you can see; empty if none")


PROMPT = """You are a careful chest radiograph reader providing an independent second read for a TB triage
workflow. Look only at this image.
1. Is it a chest radiograph? Which projection? Is the quality adequate for interpretation?
2. List any abnormalities you can actually see (short names, with side/zone if clear).
3. Give the likelihood (0-100) that this image shows radiographic features of pulmonary tuberculosis,
   active or prior (upper-zone opacities, cavitation, nodular/fibrotic change, hilar lymphadenopathy,
   pleural effusion, miliary pattern).
Do not guess about things you cannot see. If the image is not interpretable, say so."""


@lru_cache
def client():
    from google import genai

    s = get_settings()
    if s.google_genai_use_vertexai:
        return genai.Client(vertexai=True, project=s.google_cloud_project or None, location=s.gemini_location)
    if not s.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY not set (or set GOOGLE_GENAI_USE_VERTEXAI=true on Google Cloud)")
    return genai.Client(api_key=s.gemini_api_key)


def independent_read(im: Image.Image) -> dict:
    from google.genai import types

    small = im.copy()
    small.thumbnail((1536, 1536))
    buf = io.BytesIO()
    small.convert("RGB").save(buf, format="JPEG", quality=92)
    model = get_settings().gemini_model
    resp = client().models.generate_content(
        model=model,
        contents=[types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg"), PROMPT],
        config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                           response_schema=IndependentRead,
                                           thinking_config=types.ThinkingConfig(thinking_level="low")),
    )
    parsed = resp.parsed or IndependentRead.model_validate_json(resp.text)
    return {**parsed.model_dump(), "model": model}
