"""CarePlix RadAI API.

Flow: an image arrives (browser upload, or a modality/PACS sending DICOM to Orthanc) -> it is stored in
Orthanc -> a study row is created in Postgres -> the pipeline runs every enabled engine -> the result and
an editable draft report are stored in Postgres -> the AI heatmap is written back to Orthanc as a new
series, so it shows up in OHIF next to the original image.
"""
from __future__ import annotations

import hmac
import io
from concurrent.futures import ThreadPoolExecutor

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from . import imaging
from .config import get_settings
from .db import Analysis, AuditEvent, Report, SessionLocal, Study, init_db, now
from .orthanc import orthanc
from .engine import registry as engine_registry
from .engine.run import analyze

s = get_settings()
app = FastAPI(title="CarePlix RadAI API", version="0.2.0",
              description="Chest X-ray research inference. Not a medical device; not for clinical use.")
app.add_middleware(CORSMiddleware, allow_origins=[o for o in s.cors_origins.split(",") if o],
                   allow_methods=["GET", "POST", "PUT"], allow_headers=["*"])
WORKERS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="radai-analysis")
PANEL_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="radai-panel")  # network-bound readers


def db():
    with SessionLocal() as session:
        yield session


@app.on_event("startup")
def startup() -> None:
    init_db()
    # Analyses interrupted by a restart would otherwise stay "running" forever: re-queue them.
    with SessionLocal() as session:
        stale = session.scalars(select(Analysis).where(Analysis.status.in_(("queued", "running")))).all()
        for a in stale:
            a.status = "queued"
            session.add(AuditEvent(study_id=a.study_id, kind="analysis_requeued",
                                   payload={"analysis_id": a.id, "reason": "API restart"}))
        session.commit()
        for a in stale:
            submit(a.id)


# ---------- serialization ----------

def study_json(st: Study, full: bool = False) -> dict:
    last = st.analyses[-1] if st.analyses else None
    out = {
        "id": st.id,
        "label": st.label,
        "modality": st.modality,
        "source": st.source,
        "created_at": st.created_at.isoformat(),
        "study_instance_uid": st.study_instance_uid,
        "ohif_url": orthanc().ohif_url(st.study_instance_uid),
        "status": last.status if last else "new",
        "triage": (last.result or {}).get("triage") if last and last.status == "completed" else None,
        "tb": (last.result or {}).get("tb") if last and last.status == "completed" else None,
        "report_status": st.report.status if st.report else None,
    }
    if full:
        out["analysis"] = analysis_json(last) if last else None
        out["report"] = {"text": st.report.text, "status": st.report.status, "reviewer": st.report.reviewer,
                         "updated_at": st.report.updated_at.isoformat()} if st.report else None
    return out


def analysis_json(a: Analysis) -> dict:
    return {"id": a.id, "status": a.status, "created_at": a.created_at.isoformat(),
            "finished_at": a.finished_at.isoformat() if a.finished_at else None,
            "error": a.error, "result": a.result,
            "has_heatmap": bool((a.result or {}).get("heatmap_source")) and a.status == "completed"}


def load_study(session: Session, study_id: str) -> Study:
    st = session.scalar(select(Study).where(Study.id == study_id)
                        .options(selectinload(Study.analyses), selectinload(Study.report)))
    if not st:
        raise HTTPException(404, "Study not found")
    return st


# ---------- status ----------

@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/status")
def status() -> dict:
    from .engine.run import available_models

    services = {}
    try:
        services["orthanc"] = {"ok": True, **orthanc().ping()}
    except Exception as e:  # noqa: BLE001
        services["orthanc"] = {"ok": False, "detail": type(e).__name__}
    if "medgemma" in s.enabled:
        from .models import medgemma

        try:
            services["medgemma"] = {"ok": True, **medgemma.health(), "url": s.medgemma_url}
        except Exception as e:  # noqa: BLE001
            services["medgemma"] = {"ok": False, "detail": type(e).__name__, "url": s.medgemma_url}
    services["gemini"] = {"ok": bool(s.gemini_api_key or s.google_genai_use_vertexai), "model": s.gemini_model,
                          "via": "vertex" if s.google_genai_use_vertexai else "api key"}
    return {"service": "careplix-radai", "available_models": sorted(available_models()), "services": services,
            "engine": engine_registry.snapshot(), "clinical_use": False}


@app.get("/api/registry")
def registry_view() -> dict:
    """Model registry with licence + performance gate status per task."""
    engine_registry.reload()
    return engine_registry.snapshot()


@app.get("/api/accuracy")
def accuracy() -> dict:
    """Held-out accuracy of every engine (written by training/eval/evaluate.py)."""
    import json


    p = s.accuracy_path
    if not p.exists():
        raise HTTPException(404, "No accuracy report yet: run `make eval`")
    return json.loads(p.read_text())


# ---------- studies ----------

@app.get("/api/studies")
def list_studies(session: Session = Depends(db)) -> list[dict]:
    rows = session.scalars(select(Study).order_by(Study.created_at.desc()).limit(200)
                           .options(selectinload(Study.analyses), selectinload(Study.report))).all()
    return [study_json(r) for r in rows]


@app.get("/api/studies/{study_id}")
def get_study(study_id: str, session: Session = Depends(db)) -> dict:
    return study_json(load_study(session, study_id), full=True)


@app.post("/api/studies", status_code=201)
def upload_study(file: UploadFile = File(...), session: Session = Depends(db)) -> dict:
    data = file.file.read(s.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File exceeds {s.max_upload_mb} MB")
    try:
        im = imaging.decode(data)
    except imaging.DecodeError as e:
        raise HTTPException(422, str(e)) from None
    dicom = data if imaging.is_dicom(data) else imaging.to_dicom(im)
    stored = orthanc().store(dicom)
    st = register(session, stored["ParentStudy"], source="upload")
    queue_analysis(session, st)
    return study_json(load_study(session, st.id))


def register(session: Session, orthanc_study_id: str, source: str) -> Study:
    existing = session.scalar(select(Study).where(Study.orthanc_study_id == orthanc_study_id))
    if existing:
        return existing
    o = orthanc()
    info = o.study(orthanc_study_id)
    inst, modality = o.first_image_instance(orthanc_study_id)
    tags = info.get("MainDicomTags", {})
    st = Study(orthanc_study_id=orthanc_study_id, orthanc_instance_id=inst,
               study_instance_uid=tags.get("StudyInstanceUID", ""),
               label=(tags.get("StudyDescription") or "Chest X-ray")[:200], modality=modality, source=source)
    session.add(st)
    session.commit()
    return st


@app.get("/api/studies/{study_id}/image")
def study_image(study_id: str, session: Session = Depends(db)) -> Response:
    st = load_study(session, study_id)
    im = imaging.decode(orthanc().instance_file(st.orthanc_instance_id))
    im.thumbnail((2048, 2048))
    buf = io.BytesIO()
    im.convert("L").save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/analyses/{analysis_id}/heatmap")
def heatmap(analysis_id: str, session: Session = Depends(db)) -> Response:
    a = session.get(Analysis, analysis_id)
    if not a or not a.heatmap:
        raise HTTPException(404, "No heatmap for this analysis")
    return Response(a.heatmap, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


# ---------- analysis ----------

@app.post("/api/studies/{study_id}/analyze", status_code=202)
def reanalyze(study_id: str, session: Session = Depends(db)) -> dict:
    st = load_study(session, study_id)
    a = queue_analysis(session, st)
    return analysis_json(a)


def queue_analysis(session: Session, st: Study) -> Analysis:
    a = Analysis(study_id=st.id, status="queued")
    session.add(a)
    session.commit()
    submit(a.id)
    return a


def submit(analysis_id: str) -> None:
    WORKERS.submit(run_analysis_safe, analysis_id)


def run_analysis_safe(analysis_id: str) -> None:
    """Worker entrypoint: thread-pool exceptions are otherwise silent and leave rows stuck in "running"."""
    import logging

    try:
        run_analysis(analysis_id)
    except Exception as e:  # noqa: BLE001
        logging.getLogger("radai").exception("analysis %s crashed", analysis_id)
        with SessionLocal() as session:
            a = session.get(Analysis, analysis_id)
            if a and a.status in ("queued", "running"):
                a.status, a.error, a.finished_at = "failed", f"{type(e).__name__}: {str(e)[:300]}", now()
                session.commit()


def run_analysis(analysis_id: str) -> None:
    with SessionLocal() as session:
        a = session.get(Analysis, analysis_id)
        st = session.get(Study, a.study_id)
        a.status = "running"
        session.commit()
        try:
            o = orthanc()
            raw = o.instance_file(st.orthanc_instance_id)
            im = imaging.decode(raw)
            result, images = analyze(im)
            if "heatmap" in images:
                a.heatmap = imaging.png_bytes(images["heatmap"])
            if s.write_back_to_pacs and "overlay" in images:  # evidence map back into the PACS study
                try:
                    tags = o.instance_tags(st.orthanc_instance_id)
                    sc = imaging.secondary_capture(
                        images["overlay"], st.study_instance_uid, tags.get("PatientID", ""),
                        tags.get("PatientName", ""), "RadAI TB evidence map (research)")
                    o.store(sc)
                    result["pacs_writeback"] = True
                except Exception as e:  # noqa: BLE001
                    result["pacs_writeback"] = f"failed: {type(e).__name__}"
            a.result = result
            a.status = "completed"
            session.add(AuditEvent(study_id=st.id, kind="analysis_completed", payload={
                "analysis_id": a.id, "triage": result.get("triage"), "audit": result.get("audit"),
                "tb": {k: (result.get("tb") or {}).get(k) for k in ("model", "call", "score", "threshold",
                                                                     "validated", "version")}}))
            if result.get("report"):
                rep = session.get(Report, st.id)
                if rep is None:
                    session.add(Report(study_id=st.id, text=result["report"], status="draft"))
                elif rep.status == "draft":
                    rep.text = result["report"]
        except Exception as e:  # noqa: BLE001
            a.status = "failed"
            a.error = f"{type(e).__name__}: {str(e)[:300]}"
            session.add(AuditEvent(study_id=st.id, kind="analysis_failed", payload={"analysis_id": a.id,
                                                                                    "error": a.error}))
        a.finished_at = now()
        session.commit()


@app.get("/api/analyses/{analysis_id}")
def get_analysis(analysis_id: str, session: Session = Depends(db)) -> dict:
    a = session.get(Analysis, analysis_id)
    if not a:
        raise HTTPException(404, "Analysis not found")
    return analysis_json(a)


# ---------- reports ----------

class ReportIn(BaseModel):
    text: str
    status: str = "draft"
    reviewer: str = ""


@app.put("/api/studies/{study_id}/report")
def save_report(study_id: str, body: ReportIn, session: Session = Depends(db)) -> dict:
    st = load_study(session, study_id)
    if body.status not in ("draft", "reviewed"):
        raise HTTPException(422, "status must be draft or reviewed")
    if body.status == "reviewed" and not body.reviewer.strip():
        raise HTTPException(422, "A reviewer name is required to mark a report reviewed")
    rep = st.report or Report(study_id=st.id)
    import hashlib

    rep.text, rep.status, rep.reviewer = body.text[:20000], body.status, body.reviewer[:120]
    session.add(rep)
    session.add(AuditEvent(study_id=st.id, actor=body.reviewer[:120] or "anonymous",
                           kind="report_reviewed" if body.status == "reviewed" else "report_saved",
                           payload={"text_sha256": hashlib.sha256(rep.text.encode()).hexdigest(),
                                    "length": len(rep.text)}))
    session.commit()
    return study_json(load_study(session, study_id), full=True)


@app.get("/api/studies/{study_id}/audit")
def study_audit(study_id: str, session: Session = Depends(db)) -> list[dict]:
    load_study(session, study_id)
    rows = session.scalars(select(AuditEvent).where(AuditEvent.study_id == study_id).order_by(AuditEvent.at)).all()
    return [{"at": r.at.isoformat(), "actor": r.actor, "kind": r.kind, "payload": r.payload} for r in rows]


# ---------- Model panel: every pre-trained reader's TB opinion beside its measured accuracy ----------

READER_INFO = {
    "medgemma-2-26b": ("MedGemma 2 26B-A4B", "medgemma_26b-q4-cpu"),
    "medgemma-2-e4b": ("MedGemma 2 E4B", "medgemma_e4b-q4-local"),
    "medgemma-1.5-4b": ("MedGemma 1.5 4B", "medgemma_1.5-4b-q4-cpu"),
}


def _measured(key: str | None) -> dict | None:
    import json


    p = s.accuracy_path
    if not key or not p.exists():
        return None
    e = json.loads(p.read_text()).get("engines", {}).get(key)
    if not e:
        return None
    t = e.get("at_threshold") or {}
    return {"auc": e.get("auc"), "auc_ci": e.get("auc_ci"), "n": e.get("n"),
            "sensitivity": t.get("sensitivity"), "specificity": t.get("specificity"),
            "threshold": t.get("threshold"), "coverage": e.get("coverage")}


@app.get("/api/panel")
def panel_readers() -> dict:
    """Readers that can be asked on demand, plus the measured accuracy of every engine on the held-out set."""
    readers = [{"id": r, "name": READER_INFO.get(r, (r, None))[0], "measured": _measured(READER_INFO.get(r, (r, None))[1])}
               for r in [x.strip() for x in s.medgemma_readers.split(",") if x.strip()] if "medgemma" in s.enabled]
    fixed = {k: _measured(k) for k in ("gemini", "xrv_abnormal", "tb_head_medsiglip", "tb_head_raddino", "tb_head_xrv",
                                       "medsiglip")}
    return {"readers": readers, "measured": fixed}


@app.post("/api/studies/{study_id}/panel/{reader}", status_code=202)
def run_panel_reader(study_id: str, reader: str, session: Session = Depends(db)) -> dict:
    allowed = [x.strip() for x in s.medgemma_readers.split(",") if x.strip()]
    if reader not in allowed or "medgemma" not in s.enabled:
        raise HTTPException(404, f"Reader not available here: {reader}")
    st = load_study(session, study_id)
    a = st.analyses[-1] if st.analyses else None
    if not a or a.status != "completed":
        raise HTTPException(409, "Run the analysis first")
    _set_panel(a.id, reader, {"status": "running", "name": READER_INFO.get(reader, (reader,))[0]})
    PANEL_WORKERS.submit(_panel_job, a.id, st.orthanc_instance_id, reader)
    return {"reader": reader, "status": "running"}


def _set_panel(analysis_id: str, reader: str, value: dict) -> None:
    with SessionLocal() as session:
        a = session.get(Analysis, analysis_id)
        result = dict(a.result or {})
        panel = dict(result.get("panel") or {})
        panel[reader] = value
        result["panel"] = panel
        a.result = result  # reassign: JSON columns are not mutation-tracked
        session.commit()


def _panel_job(analysis_id: str, instance_id: str, reader: str) -> None:
    import time as _t

    from .models import medgemma

    name, key = READER_INFO.get(reader, (reader, None))
    t0 = _t.monotonic()
    try:
        im = imaging.decode(orthanc().instance_file(instance_id))
        out = medgemma.read_tb(im, reader)
        val = {"status": "completed", "name": name, **out, "seconds": round(_t.monotonic() - t0, 1),
               "measured": _measured(key)}
    except Exception as e:  # noqa: BLE001
        val = {"status": "failed", "name": name, "detail": f"{type(e).__name__}: {str(e)[:200]}",
               "seconds": round(_t.monotonic() - t0, 1)}
    _set_panel(analysis_id, reader, val)
    with SessionLocal() as session:
        a = session.get(Analysis, analysis_id)
        session.add(AuditEvent(study_id=a.study_id, kind="panel_read",
                               payload={"analysis_id": analysis_id, "reader": reader, "status": val["status"],
                                        "tb_likelihood": val.get("tb_likelihood")}))
        session.commit()


# ---------- PACS: Orthanc notifies us of new studies ----------

class OrthancEvent(BaseModel):
    study: str


def check_webhook(x_radai_token: str = Header(default="")) -> None:
    if not hmac.compare_digest(x_radai_token, s.webhook_token):
        raise HTTPException(401, "Bad webhook token")


@app.post("/api/orthanc/stable-study", dependencies=[Depends(check_webhook)])
def orthanc_stable_study(ev: OrthancEvent, session: Session = Depends(db)) -> dict:
    """Called by Orthanc's Lua hook when a study finishes arriving (C-STORE, DICOMweb STOW, upload)."""
    existing = session.scalar(select(Study).where(Study.orthanc_study_id == ev.study))
    if existing:
        return {"status": "known", "id": existing.id}
    try:
        st = register(session, ev.study, source="pacs")
    except LookupError:
        return {"status": "ignored", "detail": "no image instances"}
    if s.auto_analyze:
        queue_analysis(session, st)
    return {"status": "queued" if s.auto_analyze else "registered", "id": st.id}
