"""Screen step: cough detection, recording quality gate and the WHO-rule suggestion (no model weights needed)."""
import numpy as np

from app import audio
from app.engine import screen

RNG = np.random.default_rng(0)


def recording(n_coughs: int = 5, seconds: float = 10.0, noise: float = 0.002, loud: float = 0.5) -> np.ndarray:
    x = RNG.normal(0, noise, int(seconds * audio.SR)).astype(np.float32)
    for i in range(n_coughs):
        start = int((1.0 + 1.6 * i) * audio.SR)
        n = int(0.3 * audio.SR)
        burst = RNG.normal(0, loud, n) * np.exp(-np.linspace(0, 6, n))
        x[start: start + n] += burst.astype(np.float32)
    return np.clip(x, -1, 1)


def test_finds_each_solicited_cough():
    q = audio.analyse(recording(5))
    assert q["coughs"] == 5
    assert q["ok"], q["reasons"]


def test_quality_gate_asks_for_retake():
    q = audio.analyse(recording(1))
    assert not q["ok"]
    assert any("Only 1 cough" in r for r in q["reasons"])
    noisy = audio.analyse(recording(5, noise=0.2))
    assert not noisy["ok"]


def test_fragment_matches_hear_input():
    x = recording(5)
    segs, _ = audio.find_coughs(x)
    clip = audio.fragment(x, segs[0][0])
    assert clip.shape == (audio.CLIP,)
    assert np.all(clip[int(audio.FRAGMENT_S * audio.SR):] == 0)  # 0.5 s of cough, then silence, like CODA
    assert audio.pad_fragment(np.ones(22050, np.float32)).shape == (audio.CLIP,)


def test_decode_roundtrip_through_ffmpeg():
    x = recording(5)
    y = audio.decode(audio.wav_bytes(x), ".wav")
    assert abs(len(y) - len(x)) < 50
    assert audio.analyse(y)["coughs"] == 5


def intake(**kw):
    base = {"age": 34, "sex": "female", "consent": True, "symptoms": {}, "risks": {}}
    base.update(kw)
    return base


def test_symptoms_send_to_xray():
    r = screen.decide(intake(symptoms={"cough": True, "cough_weeks": 3}), None)
    assert r["decision"] == "xray" and "cough" in r["reasons"][0]
    assert r["suggestion_only"]


def test_risk_group_and_age_send_to_xray_without_symptoms():
    assert screen.decide(intake(risks={"contact": True}), None)["decision"] == "xray"
    assert screen.decide(intake(age=67), None)["decision"] == "xray"


def test_no_symptoms_no_risk_no_xray():
    r = screen.decide(intake(), None)
    assert r["decision"] == "no_xray"


def research_cough(flag: bool, counts: bool):
    return {"primary": "cough-head-hear", "counts_in_decision": counts, "quality": {"ok": True, "reasons": []},
            "models": {"cough-head-hear": {"score": 0.9 if flag else 0.1, "flag": flag}}}


def test_unvalidated_cough_model_never_changes_the_suggestion():
    r = screen.decide(intake(), research_cough(True, counts=False))
    assert r["decision"] == "no_xray"
    assert any("research only" in n for n in r["notes"])


def test_validated_cough_model_only_escalates():
    assert screen.decide(intake(), research_cough(True, counts=True))["decision"] == "xray"
    # a negative cough never sends a symptomatic person home
    r = screen.decide(intake(symptoms={"fever": True}), research_cough(False, counts=True))
    assert r["decision"] == "xray" and r["priority"] == "standard"


def test_clinical_inputs_for_cough_heads():
    c = screen.clinical(intake(sex="male", symptoms={"fever": True, "cough_weeks": 2}, risks={"smoker": True}))
    assert c["sex_male"] == 1 and c["fever"] == 1 and c["cough_weeks"] == 2 and c["smoked_last_week"] == 1
    assert c["night_sweats"] is None
