"""MedSigLIP (google/medsiglip-448): zero-shot image-text matching for chest X-ray findings.

For each finding we compare the image against a "present" and an "absent" description and report the
softmax preference for "present". It is an exploratory similarity signal, not a trained classifier or
a probability. Gated model: accept the HAI-DEF terms on Hugging Face and log in first.
"""
from __future__ import annotations

from functools import lru_cache

from PIL import Image

from ..config import get_settings
from . import device, local_model_dir

PROMPTS = {
    "Upper-lobe opacity or cavitation (TB pattern)": (
        "chest x-ray with upper lobe opacities and cavitation",
        "chest x-ray with clear upper lobes",
    ),
    "Consolidation": ("chest x-ray showing lung consolidation", "chest x-ray without consolidation"),
    "Pleural effusion": ("chest x-ray showing pleural effusion", "chest x-ray without pleural effusion"),
    "Pneumothorax": ("chest x-ray showing pneumothorax", "chest x-ray without pneumothorax"),
    "Cardiomegaly": ("chest x-ray showing an enlarged heart", "chest x-ray with normal heart size"),
    "Nodule or mass": ("chest x-ray showing a lung nodule or mass", "chest x-ray without nodules"),
    "Hilar lymphadenopathy": ("chest x-ray showing hilar lymphadenopathy", "chest x-ray with normal hila"),
    "Miliary pattern": ("chest x-ray with miliary nodular pattern", "chest x-ray with clear lung fields"),
}


@lru_cache
def model():
    from transformers import AutoModel, AutoProcessor

    mid = local_model_dir(get_settings().medsiglip_id)
    proc = AutoProcessor.from_pretrained(mid)
    m = AutoModel.from_pretrained(mid).to(device()).eval()
    texts = [t for pair in PROMPTS.values() for t in pair]
    import torch

    tok = proc(text=texts, padding="max_length", return_tensors="pt").to(device())
    with torch.inference_mode():
        t = m.get_text_features(**tok)
        t = getattr(t, "pooler_output", t)
        t = t / t.norm(dim=-1, keepdim=True)
    return proc, m, t


def analyze(im: Image.Image):
    """One forward pass -> (L2-normalised image embedding as numpy, zero-shot finding scores)."""
    import torch

    proc, m, text_emb = model()
    inputs = proc(images=[im.convert("RGB")], return_tensors="pt").to(device())
    with torch.inference_mode():
        v = m.get_image_features(**inputs)
        v = getattr(v, "pooler_output", v)
        v = v / v.norm(dim=-1, keepdim=True)
        logits = (v @ text_emb.T)[0] * m.logit_scale.exp()
    out = []
    for i, name in enumerate(PROMPTS):
        pair = torch.softmax(logits[2 * i : 2 * i + 2], dim=0)
        out.append({"name": name, "score": float(pair[0]), "source": "MedSigLIP zero-shot"})
    return v[0].float().cpu().numpy(), sorted(out, key=lambda r: r["score"], reverse=True)


def run(im: Image.Image) -> list[dict]:
    return analyze(im)[1]


def embed(im: Image.Image):
    return analyze(im)[0]
