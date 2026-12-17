"""Multi-module engine rules: triage, report post-check and Track suggestions (no model weights needed)."""
from app.engine import multi, track


def f(name, score, thr=0.5, **kw):
    return {"name": name, "score": score, "threshold": thr, "flag": score >= thr, "validated": False, **kw}


def test_head_ct_bleed_is_read_first_and_urgent_followup():
    findings = [f("Any intracranial haemorrhage", 0.93, model="ianpan/ct-head-hemorrhage-detection"),
                f("Subdural haemorrhage", 0.81), f("Epidural haemorrhage", 0.04)]
    t = multi.triage("head_ct", findings, {}, [])
    assert t["priority"] == "review first"
    assert any("research only" in r for r in t["reasons"])
    fu = track.suggest("head_ct", {"findings": findings})
    assert fu[0]["kind"] == "neuro_urgent" and fu[0]["urgency"] == "urgent" and fu[0]["due_days"] == 0


def test_chest_ct_small_nodule_is_follow_up_not_urgent():
    findings = [f("Lung nodule", 0.9, diameter_mm=7.0)]
    assert multi.triage("chest_ct", findings, {}, [])["priority"] == "routine"
    fu = track.suggest("chest_ct", {"findings": findings, "measurements": {}})
    assert fu[0]["title"].startswith("Repeat chest CT") and "Fleischner" in fu[0]["source"]["rule"]
    big = [f("Lung nodule", 0.9, diameter_mm=12.0)]
    assert multi.triage("chest_ct", big, {}, [])["priority"] == "review first"


def test_calcium_and_emphysema_follow_ups():
    meas = {"Coronary calcium (Agatston)": {"value": 240, "unit": "", "model": "ai-cac"},
            "Emphysema (LAA-950)": {"value": 9.1, "unit": "%"}}
    kinds = {x["kind"] for x in track.suggest("chest_ct", {"findings": [], "measurements": meas})}
    assert kinds == {"cardiology", "spirometry"}
    assert multi.verified_concepts("chest_ct", [], meas) == {"calcium", "emphysema"}


def test_report_post_check_flags_unverified_findings():
    concepts = multi.verified_concepts("head_ct", [f("Subdural haemorrhage", 0.9)], {})
    text = ("A subdural haemorrhage was flagged by the screening model. There is a skull fracture. "
            "No midline shift is identified.")
    assessed = multi.assessed_concepts("head_ct", [f("Subdural haemorrhage", 0.9)], {})
    flags = multi.unsupported("head_ct", text, concepts, assessed)
    assert [x["concept"] for x in flags] == ["fracture", "midline_shift: not assessed by any model"]


def test_tb_positive_suggests_sputum_test():
    fu = track.suggest("chest_xray", {"tb": {"call": "positive", "score": 0.97, "model": "tb-head-raddino"}})
    assert fu[0]["kind"] == "sputum_test" and fu[0]["urgency"] == "urgent"
    assert track.suggest("chest_xray", {"tb": {"call": "negative"}}) == []


def test_post_check_catches_out_of_exam_reassurance():
    text = "The lungs are clear without focal consolidation. No acute bony abnormality is identified."
    flags = multi.unsupported("msk_xray", text, set())
    assert flags and "outside this exam" in flags[0]["concept"]


def test_no_findings_means_no_draft():
    out = multi._finish("msk_xray", [], {}, ["No fracture model result: read manually"], {},
                        {"_t0": 0.0, "steps": []})
    assert out["report_parts"] is None and "No AI draft for this study" in out["report"]
    assert out["engines"]["medgemma"]["state"] == "skipped"


def test_xraydar_findings_only_escalate():
    from app.engine import decide

    routine = {"priority": "routine", "reasons": []}
    hot = [{"name": "Pneumothorax", "score": 0.81, "flag": True, "urgency": "critical", "validated": False}]
    cold = [{"name": "Scoliosis", "score": 0.9, "flag": True, "urgency": "non-urgent", "validated": False}]
    up = decide.escalate_for_findings(routine, hot)
    assert up["priority"] == "review first" and "research only" in up["reasons"][0]
    assert decide.escalate_for_findings(routine, cold) == routine
    manual = {"priority": "manual read", "reasons": ["No validated TB model"]}
    assert decide.escalate_for_findings(manual, hot)["priority"] == "manual read"
    assert decide.concepts_of(["Pleural effusion", "Rib fracture", "Bulla"]) == {"effusion", "fracture"}


def test_calcium_volume_and_per_side_laa_do_not_trigger_followups():
    meas = {"Coronary artery calcium (Agatston-equivalent)": {"value": 40, "unit": "Agatston", "model": "ai-cac"},
            "Coronary artery calcium volume": {"value": 150.0, "unit": "mm3", "model": "ai-cac"},
            "Emphysema (LAA-950)": {"value": 3.2, "unit": "% of lung volume"},
            "Emphysema (LAA-950), left lung": {"value": 7.5, "unit": "% of lung volume"}}
    assert track.suggest("chest_ct", {"findings": [], "measurements": meas}) == []


def test_msk_draft_cannot_reassure_beyond_the_fracture_model():
    text = ("No fracture is identified. The osseous structures appear intact. No significant joint space narrowing "
            "or dislocations are observed. The soft tissues are unremarkable.")
    assessed = multi.assessed_concepts("msk_xray", [f("Fracture", 0.1)], {})
    flags = multi.unsupported("msk_xray", text, set(), assessed)
    assert [x["sentence"][:12] for x in flags] == ["The osseous ", "No significa", "The soft tis"]


def test_missing_fracture_head_is_not_a_finding(monkeypatch):
    from PIL import Image

    from app.models import fracture

    monkeypatch.setattr(fracture, "run", lambda im, operating_point=None: {
        "fracture": {"score": None, "threshold": None, "flag": None, "model": None, "version": None},
        "boxes": [], "models": {"fracture_head": {"ok": False, "error": "FractureModelMissing: none", "ms": 3}}})
    monkeypatch.setattr(multi, "draft", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not draft")))
    out = multi.analyze_msk(Image.new("L", (64, 64)), b"x")
    assert out["findings"] == [] and "No AI draft for this study" in out["report"]
    assert out["engines"]["fracture_head"]["state"] == "failed"
    assert multi.gate_status("", "fracture_detect")["validated"] is False


def test_reported_measurement_is_supported_but_an_invented_one_is_not():
    meas = {"Coronary artery calcium (Agatston-equivalent)": {"value": 0.0, "unit": "Agatston"}}
    concepts = multi.verified_concepts("chest_ct", [], meas)
    assessed = multi.assessed_concepts("chest_ct", [], meas)
    ok = "Coronary artery calcium (Agatston-equivalent) is 0.0 Agatston."
    assert multi.unsupported("chest_ct", ok, concepts, assessed) == []
    bad = "There is dense coronary calcification."
    assert [f["concept"] for f in multi.unsupported("chest_ct", bad, concepts, assessed)] == ["calcium"]


def test_single_ct_slice_asks_for_the_whole_series(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "ct_url", "https://ct.example")
    out = multi.analyze_ct("chest_ct", "series-1", {"instances": 1}, lambda: b"x")
    assert out["findings"] == [] and "upload the whole series" in out["notes"][0]
    assert "No AI draft for this study" in out["report"]
