"""The radiologist's flows through the API: sign and lock a report, addenda, verdicts on AI outputs, critical-result
communication, the radiologist's own follow-ups, and screening parked for Phase 2.

Runs against a throwaway SQLite database (the endpoints use only portable SQL); Orthanc is not needed because the
DICOM header and prior studies are optional extras that degrade to empty."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import main
from app.db import Analysis, Base, FollowUp, Report, Study

ME = {"x-careplix-user": "reader.one@careplix.com"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite:///{tmp_path / 'radai.db'}", future=True)
    Base.metadata.create_all(eng)
    Session = sessionmaker(eng, expire_on_commit=False)

    def db():
        with Session() as s:
            yield s

    main.app.dependency_overrides[main.db] = db
    monkeypatch.setattr(main, "dicom_context", lambda st: {})
    monkeypatch.setattr(main, "priors", lambda session, st: [])
    with Session() as s:
        st = Study(id="st1", orthanc_study_id="o1", orthanc_instance_id="i1", study_instance_uid="1.2.3",
                   label="Head CT", modality="CT", module="head_ct")
        s.add(st)
        s.add(Analysis(id="an1", study_id="st1", status="completed",
                       result={"triage": {"priority": "review first", "reasons": ["Bleed flagged"]},
                               "findings": [{"name": "Intracranial haemorrhage", "flag": True, "score": 0.9}]}))
        s.add(Report(study_id="st1", text="Draft text", status="draft"))
        s.add(FollowUp(id="fs1", kind="sputum", title="Sputum test", screening_id="sc1"))
        s.commit()
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_signed_report_is_final_and_takes_addenda(client):
    r = client.post("/api/studies/st1/report/addenda", json={"text": "too early"}, headers=ME)
    assert r.status_code == 409  # a draft is edited, not amended
    r = client.put("/api/studies/st1/report", json={"text": "Final text", "status": "reviewed"}, headers=ME)
    assert r.status_code == 200
    rep = r.json()["report"]
    assert rep["status"] == "reviewed" and rep["reviewer"] == ME["x-careplix-user"] and rep["signed_at"]
    r = client.put("/api/studies/st1/report", json={"text": "Changed after signing", "status": "draft"}, headers=ME)
    assert r.status_code == 409
    r = client.post("/api/studies/st1/report/addenda", json={"text": "Comparison with prior: unchanged."}, headers=ME)
    assert r.status_code == 201
    rep = r.json()["report"]
    assert rep["text"] == "Final text"
    assert rep["addenda"][0]["text"] == "Comparison with prior: unchanged."
    assert rep["addenda"][0]["by"] == ME["x-careplix-user"]
    kinds = [e["kind"] for e in client.get("/api/studies/st1/audit").json()]
    assert "report_reviewed" in kinds and "report_addendum" in kinds


def test_verdicts_on_ai_outputs(client):
    r = client.put("/api/studies/st1/feedback", json={"item": "priority", "verdict": "agree"}, headers=ME)
    assert r.status_code == 200
    r = client.put("/api/studies/st1/feedback", headers=ME,
                   json={"item": "Intracranial haemorrhage", "verdict": "disagree", "note": "Calcified falx"})
    assert {(f["item"], f["verdict"]) for f in r.json()["feedback"]} == {
        ("priority", "agree"), ("Intracranial haemorrhage", "disagree")}
    # changing your mind replaces your verdict; clearing removes it
    client.put("/api/studies/st1/feedback", json={"item": "priority", "verdict": "disagree"}, headers=ME)
    r = client.put("/api/studies/st1/feedback", json={"item": "Intracranial haemorrhage", "verdict": ""}, headers=ME)
    assert [(f["item"], f["verdict"]) for f in r.json()["feedback"]] == [("priority", "disagree")]
    assert client.get("/api/studies/st1").json()["feedback"][0]["verdict"] == "disagree"
    summary = client.get("/api/feedback").json()
    assert summary["modules"]["head_ct"] == {"agree": 0, "disagree": 1, "studies": 1, "readers": 1}
    assert client.put("/api/studies/st1/feedback", json={"item": "x", "verdict": "maybe"}, headers=ME).status_code == 422
    assert client.put("/api/studies/st1/feedback", json={"item": "x", "verdict": "agree"}).status_code == 422  # no reader


def test_critical_result_communication(client):
    assert client.get("/api/studies").json()[0]["communicated_at"] is None
    r = client.post("/api/studies/st1/communications", headers=ME,
                    json={"to": "Dr Rao", "role": "ED physician", "method": "phone", "note": "Read back confirmed"})
    assert r.status_code == 201
    c = r.json()["communications"][0]
    assert (c["to"], c["role"], c["method"], c["by"]) == ("Dr Rao", "ED physician", "phone", ME["x-careplix-user"])
    assert client.get("/api/studies").json()[0]["communicated_at"] == c["at"]
    assert client.get("/api/studies/st1").json()["communications"][0]["to"] == "Dr Rao"
    assert client.post("/api/studies/st1/communications", json={"to": "", "method": "phone"},
                       headers=ME).status_code == 422
    assert client.post("/api/studies/st1/communications", json={"to": "Dr Rao", "method": "fax"},
                       headers=ME).status_code == 422


def test_radiologist_recommends_a_follow_up(client):
    r = client.post("/api/followups", headers=ME,
                    json={"study_id": "st1", "title": "Repeat CT head in 24 hours", "urgency": "urgent", "due_days": 1})
    assert r.status_code == 201
    f = r.json()
    assert (f["status"], f["owner"], f["kind"], f["study_id"]) == ("open", ME["x-careplix-user"], "radiologist", "st1")
    assert client.post("/api/followups", json={"study_id": "st1", "title": " "}, headers=ME).status_code == 422
    assert client.post("/api/followups", json={"study_id": "nope", "title": "x"}, headers=ME).status_code == 404


def test_screening_is_parked(client):
    assert not main.s.screening_on
    assert client.get("/api/screenings").status_code == 404
    assert client.post("/api/screenings", json={"consent": True}).status_code == 404
    assert client.get("/api/screenings/sc1").status_code == 404
    # follow-ups that belong only to a screening stay out of Track while screening is parked
    assert all(f["study_id"] for f in client.get("/api/followups").json())
    assert client.get("/api/studies/st1").json()["screening"] is None


def test_remove_from_worklist_hides_never_deletes_and_restores(client, monkeypatch):
    monkeypatch.setattr(main, "orthanc", lambda: type("O", (), {"ohif_url": staticmethod(lambda uid: "")})())
    assert [s["id"] for s in client.get("/api/studies").json()] == ["st1"]
    assert client.post("/api/studies/st1/archive", json={"reason": "  "}, headers=ME).status_code == 422
    r = client.post("/api/studies/st1/archive", json={"reason": "Duplicate of an earlier upload"}, headers=ME)
    assert r.status_code == 200 and r.json()["archived_at"] and r.json()["archive_reason"] == "Duplicate of an earlier upload"
    assert client.get("/api/studies").json() == []
    assert [s["id"] for s in client.get("/api/studies?archived=true").json()] == ["st1"]
    st = client.get("/api/studies/st1").json()  # still there, with its analysis and report
    assert st["analysis"]["status"] == "completed" and st["report"]["text"] == "Draft text"
    r = client.post("/api/studies/st1/restore", headers=ME)
    assert r.status_code == 200 and r.json()["archived_at"] is None
    assert [s["id"] for s in client.get("/api/studies").json()] == ["st1"]
    kinds = [e["kind"] for e in client.get("/api/studies/st1/audit").json()]
    assert kinds[-2:] == ["archived", "restored"]


def test_ct_and_xray_analyses_run_in_separate_lanes(client, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    eng = main.app.dependency_overrides[main.db]  # reuse the test database for lane lookups
    with next(eng()) as s:
        s.add(Study(id="cx1", orthanc_study_id="o2", orthanc_instance_id="i2", study_instance_uid="1.2.4",
                    label="Chest X-ray", modality="CR", module="chest_xray"))
        s.add(Analysis(id="an2", study_id="cx1", status="queued"))
        s.commit()
        bind = s.get_bind()
    monkeypatch.setattr(main, "SessionLocal", sessionmaker(bind, expire_on_commit=False))
    assert main.lane("an1") is main.LANES["ct"]
    assert main.lane("an2") is main.LANES["xray"]
    assert main.lane("missing") is main.LANES["xray"]


def test_customer_view_over_http(client):
    import json

    from tests.test_audience import DENY

    hospital = {"x-careplix-user": "radiologist@hospital.org"}
    for path in ("/api/registry", "/api/accuracy", "/api/panel", "/api/status"):
        assert client.get(path, headers=hospital).status_code == 404, path
    assert client.get("/api/audience", headers=hospital).json() == {"audience": "customer", "can_switch": False}
    asked = client.get("/api/audience", headers={**ME, "x-radai-audience": "internal"}).json()
    assert asked == {"audience": "internal", "can_switch": True}
    st = client.get("/api/studies/st1", headers=hospital).json()
    assert not DENY.search(json.dumps(st)), DENY.search(json.dumps(st))[0]
    assert st["analysis"]["result"]["findings"] == []  # not from a cleared model
    log = client.get("/api/studies/st1/audit", headers=hospital).json()
    assert all("audit" not in e["payload"] for e in log)
    assert client.get("/api/about", headers=hospital).json()["products"]
