"""What a radiologist sees: clinical reasons apart from governance, time-critical studies, bleed types, routing."""
from app import modules
from app.engine import present
from app.engine.multi import name_bleed_types


def test_reasons_split_from_governance():
    result = {"triage": {"priority": "review first", "reasons": [
        "TB model above threshold (0.42 ≥ 0.32)",
        "Non-commercial testing: TB model passed the performance gate; licence not cleared for commercial use",
        "Pneumothorax (critical, 0.99) (research only, findings model not gate-cleared)",
        "Fracture: research only, model not yet gate-cleared",
    ]}, "quality": {"status": "ok"},
        "tb": {"call": "positive", "score": 0.42, "threshold": 0.32, "gates": {"performance_gate": {"passed": True}}},
        "findings": [{"name": "Pneumothorax", "flag": True, "urgency": "critical", "score": 0.99, "validated": False}]}
    token = present.set_audience("internal")
    try:
        v = present.view(result)
    finally:
        present._audience.reset(token)
    assert v["priority"] == "review first"
    assert v["reasons"] == ["TB screening positive", "Pneumothorax (critical)"]  # clinical words, no scores
    assert len(v["notes"]) == 3 and present.RESEARCH_NOTE in v["notes"]
    assert v["critical"] is False  # the pneumothorax came from a research-only model


def test_gate_cleared_bleed_is_time_critical():
    result = {"triage": {"priority": "review first", "reasons": ["Any intracranial haemorrhage flagged (1.00 ≥ 0.09)"]},
              "findings": [{"name": "Any intracranial haemorrhage", "flag": True, "validated": True, "score": 1.0}]}
    assert present.view(result)["critical"] is True
    result["findings"][0]["validated"] = False
    assert present.view(result)["critical"] is False
    assert present.view({"triage": None}) is None


def test_bleed_types_named_at_even_odds():
    def f(name, score, thr):
        return {"name": name, "score": score, "threshold": thr, "flag": score >= thr, "location": "axial slices 1-2"}
    out = {x["name"]: x for x in name_bleed_types([
        f("Any intracranial haemorrhage", 0.999, 0.087), f("Subdural haemorrhage", 0.996, 0.064),
        f("Epidural haemorrhage", 0.15, 0.044), f("Intraventricular haemorrhage", 0.008, 0.93)])}
    assert out["Any intracranial haemorrhage"]["threshold"] == 0.087  # triage threshold untouched
    assert out["Subdural haemorrhage"]["flag"] and out["Subdural haemorrhage"]["threshold"] == 0.5
    assert not out["Epidural haemorrhage"]["flag"] and "location" not in out["Epidural haemorrhage"]
    assert out["Epidural haemorrhage"]["score"] == 0.15  # scores never change
    assert out["Intraventricular haemorrhage"]["threshold"] == 0.93
    # no bleed flagged: no type is named, however high its own score
    none = name_bleed_types([f("Any intracranial haemorrhage", 0.05, 0.087), f("Subdural haemorrhage", 0.6, 0.064)])
    assert not any(x["flag"] for x in none)


def test_routing_reads_supported_studies_only():
    assert modules.detect("CT", "HEAD") == "head_ct"
    assert modules.detect("CT", "", "CT LUNG SCREEN") == "chest_ct"
    assert modules.detect("CT", "", "e+1") == "chest_ct"  # an oddly labelled CT is still read as chest
    assert modules.detect("CT", "", "CT CHEST ABDOMEN PELVIS") == "chest_ct"
    assert modules.detect("CT", "ABDOMEN") == "unknown"
    assert modules.detect("NM", "WHOLE BODY", "Whole Body Bone") == "unknown"
    assert modules.detect("DX", "HAND") == "msk_xray"
    assert modules.detect("OT") == "chest_xray"
    assert "nuclear medicine" in modules.unsupported("NM", "WHOLE BODY")
    assert "ABDOMEN" in modules.unsupported("CT", "ABDOMEN")
