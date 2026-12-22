"""CarePlix decision layer: turns model outputs into a triage decision a clinician can trust.

Principles (safety-first, asymmetric):
- Image quality first: a non-chest or non-diagnostic image is never auto-triaged.
- Uncertainty: scores within the task's band around the threshold are "indeterminate" -> human review.
- Disagreement can only ESCALATE priority, never downgrade it.
- Only gate-passing (or, in research mode, clearly labelled primary) outputs become "verified findings".
- Anything a model says that isn't backed by a verified finding is flagged as unsupported.
"""
from __future__ import annotations

import re

SECOND_OPINION_ESCALATE = 0.60  # independent reader TB likelihood that escalates a negative/indeterminate call


def tb_decision(tb: dict | None, band: float) -> dict:
    if not tb:
        return {"call": "unavailable", "reason": "No TB model ran"}
    s, t = tb["score"], tb["threshold"]
    if abs(s - t) < band:
        call = "indeterminate"
    else:
        call = "positive" if s >= t else "negative"
    return {"call": call, "score": s, "threshold": t, "band": band, "operating_point": tb["operating_point"],
            "margin": round(s - t, 4)}


def quality_gate(read: dict | None) -> dict:
    if not read:
        return {"status": "unchecked", "reason": "No quality reader available; radiologist must confirm view"}
    if not read.get("is_chest_xray"):
        return {"status": "reject", "reason": "Not a chest radiograph", **_q(read)}
    if read.get("image_quality") == "non-diagnostic":
        return {"status": "reject", "reason": read.get("quality_notes") or "Non-diagnostic image", **_q(read)}
    if read.get("projection") == "lateral":
        return {"status": "reject", "reason": "Lateral view: TB model validated on frontal views only", **_q(read)}
    return {"status": "limited" if read.get("image_quality") == "limited" else "ok",
            "reason": read.get("quality_notes", ""), **_q(read)}


def _q(read: dict) -> dict:
    return {"projection": read.get("projection"), "image_quality": read.get("image_quality")}


def disagreements(tb: dict, second: dict | None, shadow_tb: list[dict]) -> list[dict]:
    out = []
    if second and tb.get("call") in ("negative", "indeterminate", "positive"):
        lk = second["tb_likelihood"] / 100
        if tb["call"] != "positive" and lk >= SECOND_OPINION_ESCALATE:
            out.append({"source": "independent reader", "escalates": True,
                        "detail": f"Independent reader TB likelihood {second['tb_likelihood']}/100 vs TB model {tb['call']}"})
        elif tb["call"] == "positive" and lk < 0.2:
            out.append({"source": "independent reader", "escalates": False,
                        "detail": f"Independent reader sees low TB likelihood ({second['tb_likelihood']}/100); "
                                  "positive call kept (disagreement never downgrades)"})
    for sh in shadow_tb:
        if sh["flag"] != (tb.get("call") == "positive") and tb.get("call") != "indeterminate":
            out.append({"source": f"shadow {sh['model']}", "escalates": False,
                        "detail": f"{sh['name']} says {'positive' if sh['flag'] else 'negative'} "
                                  f"({sh['score']:.2f} vs {sh['threshold']:.2f}); not validated, logged only"})
    return out


def triage(quality: dict, tb: dict, disagree: list[dict], primary_validated: bool, gate_note: str = "") -> dict:
    if quality["status"] == "reject":
        return {"priority": "check image", "reasons": [quality["reason"]]}
    reasons = []
    if tb["call"] == "unavailable":
        return {"priority": "manual read", "reasons": ["No validated TB model available for this study"]}
    if tb["call"] == "positive":
        reasons.append(f"TB model above threshold ({tb['score']:.2f} ≥ {tb['threshold']:.2f})")
    if tb["call"] == "indeterminate":
        reasons.append(f"TB model indeterminate ({tb['score']:.2f}, threshold {tb['threshold']:.2f} ± {tb['band']})")
    reasons += [d["detail"] for d in disagree if d["escalates"]]
    if quality["status"] == "limited":
        reasons.append(f"Limited image quality: {quality['reason']}")
    if not primary_validated:
        reasons.append(gate_note or "Research mode: TB model has not passed all CarePlix gates")
    urgent = tb["call"] in ("positive", "indeterminate") or any(d["escalates"] for d in disagree)
    return {"priority": "review first" if urgent else "routine", "reasons": reasons}


def escalate_for_findings(tri: dict, findings: list[dict]) -> dict:
    """Findings can only raise priority: an urgent or critical finding over threshold makes a routine study
    read-first. A manual-read study stays manual read, with the findings added as reasons."""
    hot = [f for f in findings if f.get("flag") and f.get("urgency") in ("urgent", "critical")]
    if not hot:
        return tri
    reasons = list(tri["reasons"])
    for f in hot:
        label = "" if f.get("validated") else " (research only, findings model not gate-cleared)"
        reasons.append(f"{f['name']} ({f['urgency']}, {f['score']:.2f}){label}")
    prio = "review first" if tri["priority"] == "routine" else tri["priority"]
    return {"priority": prio, "reasons": reasons}


def concepts_of(names: list[str]) -> set[str]:
    """Report concepts a list of finding names supports (so the post-check accepts sentences about them)."""
    return {c for n in names for c, pat in CONCEPTS.items() if re.search(pat, n, re.I)}


# ---- unsupported-statement check on the drafted report ----

CONCEPTS = {
    "tuberculosis": r"tubercul|\bTB\b|cavit|miliary|granulom",
    "effusion": r"effusion|blunt(ed|ing) of the (costophrenic|cp)",
    "pneumothorax": r"pneumothora",
    "consolidation": r"consolidat|air[- ]space (disease|opacit)",
    "pneumonia": r"pneumonia|infect",
    "nodule_mass": r"nodul|\bmass\b|neoplas|malignan|cancer|tumou?r",
    "cardiomegaly": r"cardiomegal|enlarged (heart|cardiac)",
    "edema": r"o?edema|congesti|heart failure",
    "fibrosis": r"fibros|fibrotic|scarring",
    "atelectasis": r"atelecta|collapse",
    "fracture": r"fractur",
    "lymphadenopathy": r"lymphadenopath|hilar enlarg",
    "opacity": r"opacit|infiltrat",
}
NEGATION = re.compile(r"\b(no|not|without|negative for|absence of|free of|rule out|ruled out|cannot|unable)\b", re.I)


NORMAL_CLAIM = re.compile(
    r"lungs? (are|is|appear|appears) (clear|normal|unremarkable)|clear lungs|normal (chest|study|radiograph|x-?ray)"
    r"|no (significant|acute|focal|abnormal)( \w+)? (findings?|abnormalit\w*|opacit\w*)"
    r"|unremarkable (chest|study|radiograph|lungs?)|within normal limits", re.I)


# "Normal"-type wording about anatomy: only a model that assessed a structure may back it ("the heart size is normal",
# "the mediastinal contours are unremarkable", "the lungs are clear", "bones are intact").
REASSURANCE = re.compile(r"\bnormal\b|unremarkable|\bclear\b|\bintact\b|within normal limits|"
                         r"no (other |further )?(acute |significant |focal )?(abnormalit|finding)", re.I)
# Sentences about how the image was taken, not about the patient: "adequate quality", "good inspiration"
TECHNIQUE = re.compile(r"projection|quality|inspiration|exposure|penetration|rotation|positioning|burned-in|marker",
                       re.I)
TB_CONTEXT = re.compile(r"tubercul|\bTB\b|screening result", re.I)
# What the AI did or did not flag, not a claim about the patient: "No other findings were flagged by the screening model"
FLAG_STATEMENT = re.compile(r"\b(no|none of the) (other |further )?(findings?|abnormalit\w*) (were|was) flagged\b", re.I)
ANATOMY_NORMAL = re.compile(r"\bnormal\b|unremarkable|\bclear\b|\bintact\b|within normal limits", re.I)


# A clinical statement inside the image-quality notes ("clear lung fields"): the quality check judges how the image
# was taken, not the patient, and it is not cleared to say anything about the lungs.
CLINICAL_WORDS = re.compile(r"\b(clear|normal|unremarkable|opacit\w*|effusion|consolidat\w*|nodul\w*|cavit\w*|heart|"
                            r"cardiac|mediastin\w*|lesion|mass|infiltrat\w*|abnormalit\w*|pathology)\b", re.I)


def technique_notes(notes: str | None) -> str:
    """The image-quality notes with any clinical clause left out: "Good inspiration, no significant rotation, clear
    lung fields." -> "Good inspiration, no significant rotation"."""
    clauses = [c.strip() for c in re.split(r"[;,.]\s*", notes or "") if c.strip()]
    return ", ".join(c for c in clauses if not CLINICAL_WORDS.search(c))


def tb_claim(sentence: str) -> str | None:
    """Which TB result a sentence states, if it states one."""
    if not TB_CONTEXT.search(sentence):
        return None
    if re.search(r"indeterminate", sentence, re.I):
        return "indeterminate"
    if re.search(r"\bno (radiographic )?features\b|not flagged|\bnegative\b", sentence, re.I):
        return "negative"
    if re.search(r"\bwere flagged\b|\bwas flagged\b|\bpositive\b|features that can be seen", sentence, re.I):
        return "positive"
    return None


def tb_statement(call: str, zones: list[str] | None = None) -> str:
    """The one sentence a draft uses for the TB result, word for word."""
    where = f" in the {' and '.join(zones)}" if zones else ""
    return {
        "positive": f"Radiographic features that can be seen in pulmonary tuberculosis were flagged by the screening "
                    f"model{where}; microbiological confirmation is required.",
        "indeterminate": f"The TB screening result is indeterminate{where}: the score is close to the alert level and "
                         "the film needs radiologist review.",
        "negative": "No radiographic features of TB were flagged by the screening model.",
    }.get(call, "No TB screening result is available for this study.")


def unsupported_statements(text: str, verified_concepts: set[str], assessed: set[str] | None = None,
                           tb_call: str | None = None) -> list[dict]:
    """Sentences the verified findings do not support:
    - stating a TB result other than the screening result (`tb_call`), for example "indeterminate" when it is
      positive;
    - claiming the lungs/study are normal when a TB finding WAS verified (a contradiction);
    - with `assessed` (the concepts some model actually checked): an absence or "normal" claim about anything no
      model assessed - "no pleural effusion", "the heart size is normal" - since saying it would reassure without
      evidence;
    - asserting a finding the engine did not verify.
    Without `assessed`, negated mentions are allowed (the earlier rule, kept for old callers)."""
    flags = []
    tb_verified = "tuberculosis" in verified_concepts
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
        s = sent.strip()
        if not s:
            continue
        claim = tb_claim(s)
        if tb_call and claim and claim != tb_call:
            flags.append({"sentence": s[:240], "concept": f"contradicts the TB screening result ({tb_call})"})
            continue
        if claim:
            continue  # the TB sentence itself, consistent with the result
        if tb_verified and NORMAL_CLAIM.search(s):
            flags.append({"sentence": s[:240], "concept": "contradicts verified TB finding"})
            continue
        if FLAG_STATEMENT.search(s) and not ANATOMY_NORMAL.search(s):
            continue  # says only what the screening model flagged
        if assessed is not None and not TECHNIQUE.search(s) and (NEGATION.search(s) or REASSURANCE.search(s)):
            mentioned = [c for c, pat in CONCEPTS.items() if re.search(pat, s, re.I)]
            missing = [c for c in mentioned if c not in assessed]
            if missing:
                flags.append({"sentence": s[:240], "concept": f"{missing[0]}: not assessed by any model"})
            elif not mentioned and REASSURANCE.search(s):
                flags.append({"sentence": s[:240], "concept": "reassurance about anatomy no model assessed"})
            continue
        if NEGATION.search(s):
            continue
        for concept, pat in CONCEPTS.items():
            if re.search(pat, s, re.I) and concept not in verified_concepts:
                flags.append({"sentence": s[:240], "concept": concept})
                break
    return flags
