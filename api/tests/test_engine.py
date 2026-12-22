"""Unit tests for the CarePlix Engine's safety rules, gates and imaging. No model weights or services needed."""
from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from app import imaging
from app.engine import decide, registry


def tb(score, thr=0.5, op="high_sensitivity"):
    return {"score": score, "threshold": thr, "operating_point": op}


# ---------- decisions ----------

def test_uncertainty_band_makes_indeterminate():
    assert decide.tb_decision(tb(0.53), 0.08)["call"] == "indeterminate"
    assert decide.tb_decision(tb(0.70), 0.08)["call"] == "positive"
    assert decide.tb_decision(tb(0.20), 0.08)["call"] == "negative"
    assert decide.tb_decision(None, 0.08)["call"] == "unavailable"


def test_bad_image_is_never_auto_triaged():
    q = decide.quality_gate({"is_chest_xray": False, "projection": "not a chest x-ray", "image_quality": "adequate"})
    t = decide.triage(q, decide.tb_decision(tb(0.1), 0.05), [], True)
    assert t["priority"] == "check image"
    lateral = decide.quality_gate({"is_chest_xray": True, "projection": "lateral", "image_quality": "adequate"})
    assert lateral["status"] == "reject"


def test_disagreement_escalates_but_never_downgrades():
    second_high = {"tb_likelihood": 85}
    neg = decide.tb_decision(tb(0.1), 0.05)
    d = decide.disagreements(neg, second_high, [])
    assert d and d[0]["escalates"]
    assert decide.triage({"status": "ok", "reason": ""}, neg, d, True)["priority"] == "review first"

    pos = decide.tb_decision(tb(0.9), 0.05)
    d2 = decide.disagreements(pos, {"tb_likelihood": 5}, [])
    assert d2 and not d2[0]["escalates"]
    assert decide.triage({"status": "ok", "reason": ""}, pos, d2, True)["priority"] == "review first"


def test_negative_with_no_signals_is_routine():
    neg = decide.tb_decision(tb(0.05), 0.05)
    assert decide.triage({"status": "ok", "reason": ""}, neg, [], True)["priority"] == "routine"


# ---------- report post-check ----------

def test_flags_contradiction_with_verified_tb():
    flags = decide.unsupported_statements(
        "The lungs are clear. There are no other significant findings. TB features flagged in the left upper zone.",
        {"tuberculosis", "opacity"})
    assert [f["concept"] for f in flags] == ["contradicts verified TB finding"]


def test_flags_added_findings_but_allows_negations():
    flags = decide.unsupported_statements(
        "No radiographic features of TB were flagged. No pleural effusion. Small right pneumothorax.", set())
    assert [f["concept"] for f in flags] == ["pneumothorax"]


# ---------- gates ----------

def test_licence_gate_requires_verified_commercial_terms():
    ok, why = registry._licence_ok({"licence": {"commercial": "allowed_with_conditions", "verified": False}})
    assert not ok and "sign-off" in why
    assert registry._licence_ok({"licence": {"commercial": "allowed_with_conditions", "verified": True}})[0]
    assert not registry._licence_ok({"licence": {"commercial": "prohibited", "verified": True}})[0]


def test_registry_blocks_research_only_models():
    registry.reload()
    for task in ("tb_screen", "report", "quality"):
        for a in registry.assignments(task):
            if not a.licence.passed:
                assert a.status == "shadow"


def test_clinical_mode_refuses_ungated_primary(monkeypatch):
    from app.config import get_settings

    registry.reload()
    monkeypatch.setattr(get_settings(), "engine_mode", "clinical")
    primary, _ = registry.route("tb_screen", {"tb-head-raddino", "tb-head-xrv"})
    assert primary is None  # nothing has passed both gates yet
    monkeypatch.setattr(get_settings(), "engine_mode", "research")
    primary, _ = registry.route("tb_screen", {"tb-head-raddino", "tb-head-xrv"})
    assert primary is not None and primary.status == "shadow"


# ---------- imaging ----------

def test_png_to_dicom_roundtrip_has_no_identity():
    im = Image.fromarray((np.random.default_rng(0).random((256, 300)) * 255).astype(np.uint8), "L").convert("RGB")
    dcm = imaging.to_dicom(im)
    assert imaging.is_dicom(dcm)
    import pydicom

    ds = pydicom.dcmread(io.BytesIO(dcm))
    assert str(ds.PatientName) == "ANONYMOUS^RESEARCH" and ds.Rows == 256 and ds.Columns == 300
    back = imaging.decode(dcm)
    assert back.size == (300, 256)


def test_rejects_tiny_and_unsupported_images():
    small = io.BytesIO()
    Image.new("RGB", (32, 32)).save(small, format="PNG")
    with pytest.raises(imaging.DecodeError):
        imaging.decode(small.getvalue())
    with pytest.raises(imaging.DecodeError):
        imaging.decode(b"not an image")


def test_flags_unchecked_reassurance_and_tb_contradictions():
    text = ("The radiograph is a PA projection of adequate quality. "
            "Radiographic features that can be seen in pulmonary tuberculosis were flagged by the screening model. "
            "The heart size is normal and the mediastinal contours are unremarkable. "
            "No pleural effusion. The lungs are otherwise clear. "
            "The screening result is indeterminate and needs radiologist review.")
    flags = decide.unsupported_statements(text, {"tuberculosis", "opacity"}, assessed={"tuberculosis"},
                                          tb_call="positive")
    concepts = [f["concept"] for f in flags]
    assert "reassurance about anatomy no model assessed" in concepts  # heart and mediastinum
    assert "effusion: not assessed by any model" in concepts
    assert "contradicts the TB screening result (positive)" in concepts
    assert not any("PA projection" in f["sentence"] for f in flags)  # technique is allowed
    assert not any("were flagged by the screening model" in f["sentence"] for f in flags)  # the TB sentence


def test_absence_allowed_only_for_assessed_findings():
    text = "No radiographic features of TB were flagged by the screening model. No pleural effusion was flagged."
    assert decide.unsupported_statements(text, set(), assessed={"tuberculosis", "effusion"}, tb_call="negative") == []
    flags = decide.unsupported_statements(text, set(), assessed={"tuberculosis"}, tb_call="negative")
    assert [f["concept"] for f in flags] == ["effusion: not assessed by any model"]


def test_tb_statement_is_the_one_sentence():
    assert decide.tb_statement("positive", ["right upper zone"]).startswith(
        "Radiographic features that can be seen in pulmonary tuberculosis were flagged by the screening model in the right upper zone")
    for call in ("positive", "indeterminate", "negative"):
        assert decide.tb_claim(decide.tb_statement(call)) == call  # the check reads our own sentence correctly


def test_saying_what_was_not_flagged_is_allowed():
    ok = ("No other findings were flagged by the screening model and the radiologist reviews the whole film. "
          "Radiographic features that can be seen in pulmonary tuberculosis were flagged by the screening model.")
    assert decide.unsupported_statements(ok, {"tuberculosis"}, assessed={"tuberculosis"}, tb_call="positive") == []
    bad = "No other findings were flagged and the lungs are otherwise clear."
    flags = decide.unsupported_statements(bad, set(), assessed={"tuberculosis"}, tb_call="negative")
    assert [f["concept"] for f in flags] == ["reassurance about anatomy no model assessed"]


def test_quality_notes_keep_technique_only():
    assert decide.technique_notes("Good inspiration, no significant rotation, clear lung fields.") == \
        "Good inspiration, no significant rotation"
    assert decide.technique_notes("Burned-in text present; lower costophrenic angles slightly cropped") == \
        "Burned-in text present, lower costophrenic angles slightly cropped"
    assert decide.technique_notes("Heart size normal; mild rotation") == "mild rotation"
    assert decide.technique_notes("") == ""
