"""What each audience may see. A customer reads clinical wording from cleared models only: no model, dataset,
vendor, gate or operating point anywhere, and research outputs never set the priority. The CarePlix team keeps
everything (it moves to the AI details tab), so hiding it loses nothing."""
import json
import re

import pytest

from app.engine import present

DENY = re.compile(r"medsiglip|rad-?dino|torchxrayvision|\bxrv\b|x-?raydar|medgemma|gemini|monai|sybil|totalseg|"
                  r"ai-cac|yolo|qure|cq500|luna16|\bnih\b|shenzhen|montgomery|fracatlas|cxr14|ianpan|"
                  r"operating.point|gate|licen|research|registry|engine 0\.|\bshadow\b|grad-cam|zero-shot", re.I)

PASSED = {"performance_gate": {"passed": True, "reasons": []}, "licence_gate": {"passed": False,
          "reasons": ["rad-dino: awaiting CarePlix legal sign-off"]}}


def cxr_tb():
    return {
        "mode": "research", "engine_version": "0.6.0", "image": {"width": 2000, "height": 2400},
        "quality": {"status": "ok", "reason": "", "projection": "PA", "image_quality": "adequate"},
        "second_opinion": {"model": "gemini-3.8-flash", "tb_likelihood": 90, "observed_findings": ["cavity"]},
        "tb": {"call": "positive", "score": 0.99, "threshold": 0.32, "band": 0.0, "flag": True, "validated": False,
               "name": "CarePlix TB head (RAD-DINO probe)", "model": "tb-head-raddino", "version": "tb-head-raddino-1",
               "operating_point": "high_sensitivity", "metrics": {"test_auc": 0.977}, "gates": PASSED},
        "tb_shadow": [{"name": "CarePlix TB head (MedSigLIP probe)", "model": "tb-head-medsiglip", "score": 0.9,
                       "threshold": 0.4, "flag": True, "status": "shadow"}],
        "disagreements": [{"source": "shadow tb-head-xrv", "escalates": False, "detail": "x says negative"}],
        "regions": [{"label": "TB model evidence", "zone": "right upper zone", "box": [0.2, 0.15, 0.25, 0.2]},
                    {"label": "XRV attention · Mass", "zone": "left lower zone", "box": [0.55, 0.6, 0.2, 0.2]}],
        "heatmap_source": "CarePlix TB head (RAD-DINO probe) (token Grad-CAM)",
        "observations": [{"name": "Miliary pattern", "source": "MedSigLIP zero-shot", "model": "medsiglip"}],
        "findings": [{"name": "Cavity", "score": 0.99, "threshold": 0.5, "flag": True, "urgency": "urgent",
                      "model": "x-raydar", "validated": False, "gates": {"name": "X-Raydar"}}],
        "verified": {"tb_screening": {"result": "positive", "evidence_location": ["right upper zone"]},
                     "other_findings": [{"name": "Cavity", "model": "X-Raydar"}]},
        "report_parts": {"patient_summary": "The X-ray shows areas that need a follow-up test.", "model": "medgemma"},
        "report": "TECHNIQUE: PA chest radiograph.\n\nFINDINGS:\nFeatures that can be seen in TB were flagged.",
        "unsupported": [], "engines": {"medgemma-2-26b": {"state": "completed"}},
        "audit": {"steps": [{"model": "tb-head-raddino"}], "registry_digest": "abc"},
        "triage": {"priority": "review first", "reasons": [
            "TB model above threshold (0.99 ≥ 0.32)",
            "Non-commercial testing: TB model passed the performance gate; licence not cleared for commercial use",
            "Cavity (urgent, 0.99) (research only, findings model not gate-cleared)"]},
    }


def cxr_normal_with_research_flag():
    r = cxr_tb()
    r["tb"].update(call="negative", score=0.07, flag=False)
    r["findings"] = [{"name": "Mediastinum widened", "score": 0.79, "threshold": 0.5, "flag": True,
                      "urgency": "critical", "model": "x-raydar", "validated": False}]
    r["triage"] = {"priority": "review first", "reasons": [
        "Mediastinum widened (critical, 0.79) (research only, findings model not gate-cleared)"]}
    return r


def head_ct_bleed():
    return {
        "module": "head_ct", "mode": "research", "engine_version": "0.6.0", "series": {"shape": [36, 512, 512]},
        "findings": [
            {"name": "Any intracranial haemorrhage", "score": 0.998, "threshold": 0.087, "flag": True,
             "model": "ianpan/ct-head-hemorrhage-detection", "validated": True, "location": "axial slices 12-30 of 36",
             "detail": "Operating point: high_sensitivity: sensitivity >= 0.95 on CQ500 development split",
             "gates": {"model_id": "ich-ianpan", "licence_gate": False}},
            {"name": "Subdural haemorrhage", "score": 0.997, "threshold": 0.5, "flag": True, "validated": True,
             "model": "ianpan/ct-head-hemorrhage-detection", "location": "axial slices 12-30 of 36 (feet to head)"},
            {"name": "Epidural haemorrhage", "score": 0.03, "threshold": 0.5, "flag": False, "validated": True,
             "model": "ianpan/ct-head-hemorrhage-detection"}],
        "evidence": [{"slice": 22, "kind": "ich_probability", "label": "Haemorrhage p=0.99 (most likely subdural 0.99)"}],
        "measurements": {}, "notes": [], "report": "EXAM: Non-contrast head CT\n\nFINDINGS:\nSubdural haemorrhage flagged.",
        "engines": {"ich-ianpan": {"version": "ianpan@abc", "detail": "36 slices used as acquired"}},
        "audit": {"steps": []},
        "triage": {"priority": "review first", "reasons": ["Any intracranial haemorrhage flagged (1.00 ≥ 0.09)"]},
    }


def chest_ct_nodules():
    return {
        "module": "chest_ct", "mode": "research", "series": {"shape": [121, 512, 512]},
        "findings": [
            {"name": "Lung nodule present", "score": 0.95, "threshold": 0.57, "flag": True, "validated": True,
             "model": "monai/lung_nodule_ct_detection", "detail": "~1 false positive per scan on LUNA16 subset0"},
            {"name": "Lung nodule 1", "score": 0.95, "threshold": 0.57, "flag": True, "validated": True,
             "diameter_mm": 5.0, "location": "left upper lobe", "slice": 81, "model": "monai/lung_nodule_ct_detection"}],
        "measurements": {"Lung cancer risk, 1 year": {"value": 0.12, "unit": "%", "model": "sybil"}},
        "evidence": [{"slice": 81, "kind": "nodule", "label": "Nodule 1: 5 mm, score 0.95, left upper lobe"},
                     {"slice": 60, "kind": "coronary_calcium", "label": "Coronary calcium (largest area)"}],
        "notes": [], "report": "EXAM: Chest CT", "engines": {"sybil": {"detail": "Sybil is validated on NLST"}},
        "triage": {"priority": "routine", "reasons": ["Lung nodule present flagged (0.95 ≥ 0.57)"]},
    }


def bone_research_only():
    return {
        "module": "msk_xray", "findings": [{"name": "Fracture", "score": 0.98, "threshold": 0.14, "flag": True,
                                            "model": "fracture-head-medsiglip", "validated": False}],
        "regions": [], "measurements": {}, "notes": [], "report": "EXAM: Musculoskeletal radiograph",
        "triage": {"priority": "review first", "reasons": ["Fracture flagged (0.98 ≥ 0.14)",
                                                           "Fracture: research only, model not yet gate-cleared"]},
    }


CASES = [cxr_tb, cxr_normal_with_research_flag, head_ct_bleed, chest_ct_nodules, bone_research_only]


@pytest.fixture()
def customer():
    token = present.set_audience("customer")
    yield
    present._audience.reset(token)


@pytest.fixture()
def internal():
    token = present.set_audience("internal")
    yield
    present._audience.reset(token)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.__name__)
def test_customer_sees_no_model_information(customer, case):
    r = case()
    shown = {"result": present.public(r), "triage": present.view(r), "tb": present.public_tb(r),
             "flagged": present.flagged_names(r)}
    text = json.dumps(shown)
    assert not DENY.search(text), DENY.search(text)[0]


def test_customer_priority_ignores_research_outputs(customer):
    assert present.view(cxr_tb())["priority"] == "review first"  # the cleared TB model flagged it
    assert present.view(cxr_tb())["reasons"] == ["TB screening positive"]
    normal = present.view(cxr_normal_with_research_flag())
    assert normal["priority"] == "routine" and normal["reasons"] == []  # a research flag never raises it
    bone = present.view(bone_research_only())
    assert bone["priority"] == "manual read"  # only a research model reads this exam
    assert present.public(cxr_tb())["findings"] == [] and present.public(cxr_tb())["regions"][0]["label"] == "AI evidence"
    assert len(present.public(cxr_tb())["regions"]) == 1  # the research model's region is gone
    assert present.public(chest_ct_nodules())["measurements"] == {}  # risk model not cleared
    assert [e["kind"] for e in present.public(chest_ct_nodules())["evidence"]] == ["nodule"]


def test_customer_head_ct_reads_clinically(customer):
    v = present.view(head_ct_bleed())
    assert v["priority"] == "review first" and v["critical"] is True
    assert v["reasons"] == ["Intracranial haemorrhage flagged: subdural"]
    shown = present.public(head_ct_bleed())
    assert shown["findings"][1]["location"] == "slices 12–30 of 36"
    assert shown["evidence"][0]["label"] == "Bleed signal 0.99 · most likely subdural"


def test_internal_keeps_everything(internal):
    for case in CASES:
        r, shown = case(), present.public(case())
        for key in ("tb_shadow", "observations", "second_opinion", "engines", "audit", "mode"):
            if key in r:
                assert shown[key] == r[key], key
        assert [f.get("model") for f in shown["findings"]] == [f.get("model") for f in r["findings"]]
        assert [f.get("gates") for f in shown["findings"]] == [f.get("gates") for f in r["findings"]]
    v = present.view(cxr_tb())
    assert v["priority"] == "review first" and present.RESEARCH_NOTE in v["notes"]
    assert v["reasons"] == ["TB screening positive", "Cavity (urgent)"]  # research flags shown, labelled in the UI


def test_unknown_audience_fails_closed(monkeypatch):
    token = present.set_audience("partner")
    try:
        assert present.audience() == "customer"
    finally:
        present._audience.reset(token)


def test_who_may_switch_view(monkeypatch):
    assert present.chosen_audience("internal", "reader@careplix.com") == "internal"
    assert present.chosen_audience("customer", "reader@careplix.com") == "customer"
    assert present.chosen_audience("internal", "radiologist@hospital.org") == "customer"  # never upgraded
    assert present.chosen_audience("", "radiologist@hospital.org") == "customer"
    assert present.chosen_audience("", "reader@careplix.com") is None  # the deployment's setting
    assert present.chosen_audience("internal", "") is None  # no account: the deployment's setting
    assert present.chosen_audience("partner", "reader@careplix.com") is None


def test_product_cards_are_plain_text():
    """The About page renders every card field as text: a YAML colon must not turn a line into a mapping."""
    from app.engine import registry

    registry.reload()
    for pid, p in registry.registry()["products"].items():
        for key in ("name", "exam", "intended_use", "output"):
            assert isinstance(p.get(key, ""), str), (pid, key)
        for key in ("performance", "limitations"):
            assert all(isinstance(x, str) for x in p.get(key) or []), (pid, key, p.get(key))


OLD_DRAFT = """CAREPLIX RADAI · AI-ASSISTED DRAFT · REQUIRES RADIOLOGIST REVIEW

TECHNIQUE: PA chest radiograph; quality adequate.

FINDINGS:
Features that can be seen in pulmonary tuberculosis were flagged in the right upper zone.

IMPRESSION:
1. TB screening positive; microbiological confirmation required.

ENGINE CHECK: the draft contains statements not backed by verified findings:
  - [effusion] Small left effusion.

TB model: CarePlix TB head (RAD-DINO probe) (tb-head-raddino-20261207), score 0.99, threshold 0.32 (high_sensitivity); performance gate passed; licence gate NOT passed (non-commercial testing only).
Engine 0.6.0 · mode research · registry 1a2b3c"""


def test_old_drafts_read_clinically():
    out = present.clean_draft(OLD_DRAFT)
    assert not DENY.search(out), DENY.search(out)[0]
    assert out.startswith("TECHNIQUE:") and "FINDINGS:" in out and "IMPRESSION:" in out
    assert "TB model:" not in out and "ENGINE CHECK" not in out and "Engine 0.6.0" not in out
    ct = present.clean_draft("EXAM: Non-contrast head ct\n\nFINDINGS:\nx\n\nAI draft by medgemma-2-26b from verified findings only.")
    assert ct == "EXAM: Non-contrast head CT\n\nFINDINGS:\nx"
