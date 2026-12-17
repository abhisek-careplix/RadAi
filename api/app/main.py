"""CarePlix RadAI API.

Flow: an image arrives (browser upload, or a modality/PACS sending DICOM to Orthanc) -> it is stored in
Orthanc -> a study row is created in Postgres -> the pipeline runs every enabled engine -> the result and
an editable draft report are stored in Postgres -> the AI heatmap is written back to Orthanc as a new
series, so it shows up in OHIF next to the original image.
"""
from __future__ import annotations

import hmac
from functools import lru_cache
import io
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from . import imaging
from .config import get_settings
from .db import Analysis, AuditEvent, Feedback, FollowUp, Report, Screening, SessionLocal, Study, init_db, now
from .orthanc import orthanc
from .engine import registry as engine_registry
from . import modules
from .engine import present, screen, track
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


@app.middleware("http")
async def audience_per_request(request, call_next):
    """Set who is reading for this request (see engine/present.py): the web app forwards the signed-in account and
    the reader's "Customer view" choice."""
    token = present.set_audience(present.chosen_audience(request.headers.get("x-radai-audience", ""),
                                                         request.headers.get("x-careplix-user", "")))
    try:
        return await call_next(request)
    finally:
        present._audience.reset(token)


# ---------- serialization ----------

def study_json(st: Study, full: bool = False, communicated_at: str | None = None) -> dict:
    last = st.analyses[-1] if st.analyses else None
    out = {
        "id": st.id,
        "label": st.label,
        "modality": st.modality,
        "source": st.source,
        "module": st.module or "chest_xray",
        "created_at": st.created_at.isoformat(),
        "study_instance_uid": st.study_instance_uid,
        "ohif_url": orthanc().ohif_url(st.study_instance_uid),
        "status": last.status if last else "new",
        "triage": present.view(last.result) if last and last.status == "completed" else None,
        "tb": present.public_tb(last.result) if last and last.status == "completed" else None,
        "report_status": st.report.status if st.report else None,
        "report_by": st.report.reviewer if st.report else "",  # the last person to save or sign it
        "communicated_at": communicated_at,  # a critical result was passed on (latest), see /communications
        "archived_at": st.archived_at.isoformat() if st.archived_at else None,
        "archive_reason": st.archive_reason or "",
        "flagged": present.flagged_names(last.result) if last and last.status == "completed" else [],
    }
    if full:
        out["analysis"] = analysis_json(last) if last else None
        out["report"] = report_json(st.report) if st.report else None
    return out


def report_json(rep: Report) -> dict:
    signed = rep.signed_at or (rep.updated_at if rep.status == "reviewed" else None)
    # an unsigned draft from an earlier engine may still carry model lines: a customer reads the clinical text only.
    # A signed report is the radiologist's own text and is never changed.
    text = rep.text if present.is_internal() or rep.status == "reviewed" else present.clean_draft(rep.text)
    return {"text": text, "status": rep.status, "reviewer": rep.reviewer, "updated_at": rep.updated_at.isoformat(),
            "signed_at": signed.isoformat() if signed else None, "addenda": rep.addenda or [],
            "source": rep.source or ""}  # ai: started from the AI draft; template; manual


def analysis_json(a: Analysis) -> dict:
    shown = present.public(a.result)
    return {"id": a.id, "status": a.status, "created_at": a.created_at.isoformat(),
            "finished_at": a.finished_at.isoformat() if a.finished_at else None,
            # the raw error names libraries and models: the AI details tab shows it to the CarePlix team
            "error": a.error if present.is_internal() else ("The AI could not finish this study" if a.error else ""),
            "result": {**shown, "triage": present.view(a.result)} if shown else shown,
            "has_heatmap": bool((shown or {}).get("heatmap_source")) and a.status == "completed"}


def internal_only() -> None:
    """Model information (registry, accuracy, model panel, service status) is for the CarePlix team only."""
    if not present.is_internal():
        raise HTTPException(404, "Not available")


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


@app.get("/api/audience")
def audience_view(x_careplix_user: str = Header(default="")) -> dict:
    """Who is reading: the web app shows model information only to the internal audience. A CarePlix account may
    switch between the two views (the web app's "Customer view" switch); every other account reads as a customer."""
    return {"audience": present.audience(), "can_switch": present.may_be_internal(x_careplix_user)}


@app.get("/api/about")
def about() -> dict:
    """The customer's "About the AI" page: one card per product, clinical words only. A detection product is listed
    while one of its models passes the task's performance gate."""
    reg = engine_registry.registry()
    cards = []
    for pid, p in (reg.get("products") or {}).items():
        if p.get("kind") == "detection" and not any(
                m in reg["models"] and engine_registry.performance_gate(m, p["task"]).passed for m in p.get("models") or []):
            continue
        cards.append({"id": pid, **{k: p[k] for k in ("name", "kind", "exam", "intended_use", "output", "performance",
                                                       "limitations") if k in p}})
    return {"products": cards,
            "use": "Decision support for qualified clinicians. The AI suggests a priority and drafts findings; the "
                   "radiologist reads every study and signs every report. Research prototype, not a medical device."}


@app.get("/api/status", dependencies=[Depends(internal_only)])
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


@app.get("/api/registry", dependencies=[Depends(internal_only)])
def registry_view() -> dict:
    """Model registry with licence + performance gate status per task."""
    engine_registry.reload()
    return engine_registry.snapshot()


@app.get("/api/accuracy", dependencies=[Depends(internal_only)])
def accuracy() -> dict:
    """Held-out accuracy of every engine (written by training/eval/evaluate.py)."""
    import json


    p = s.accuracy_path
    if not p.exists():
        raise HTTPException(404, "No accuracy report yet: run `make eval`")
    return json.loads(p.read_text())


# ---------- studies ----------

def signed_in(x_careplix_user: str = Header(default="")) -> str:
    """The CarePlix account the web app's Google sign-in (IAP) vouches for, forwarded by the web proxy; empty when
    running without sign-in (local). The API itself is private: only the web app and Orthanc can call it."""
    return x_careplix_user.strip()[:120]


@app.get("/api/studies")
def list_studies(archived: bool = False, session: Session = Depends(db)) -> list[dict]:
    """The worklist (newest first); `archived=true` lists the studies removed from it instead."""
    rows = session.scalars(select(Study).where(Study.archived_at.is_not(None) if archived else Study.archived_at.is_(None))
                           .order_by(Study.created_at.desc()).limit(200)
                           .options(selectinload(Study.analyses), selectinload(Study.report))).all()
    told = {sid: at.isoformat() for sid, at in session.execute(
        select(AuditEvent.study_id, func.max(AuditEvent.at)).where(
            AuditEvent.kind == "critical_result_communicated", AuditEvent.study_id.in_([r.id for r in rows]))
        .group_by(AuditEvent.study_id)).all()}
    return [study_json(r, communicated_at=told.get(r.id)) for r in rows]


@app.get("/api/studies/by-uid/{study_instance_uid}")
def study_by_uid(study_instance_uid: str, session: Session = Depends(db)) -> dict:
    """The RadAI study for a DICOM StudyInstanceUID (OHIF's "Back to RadAI" link carries only that)."""
    st = session.scalar(select(Study).where(Study.study_instance_uid == study_instance_uid, Study.archived_at.is_(None))
                        .order_by(Study.created_at.desc()))
    if st is None:
        raise HTTPException(404, "This study is not on the worklist")
    return {"id": st.id}


@app.get("/api/studies/{study_id}")
def get_study(study_id: str, session: Session = Depends(db)) -> dict:
    st = load_study(session, study_id)
    comms = communications(session, study_id)
    out = study_json(st, full=True, communicated_at=comms[-1]["at"] if comms else None)
    out["communications"] = comms
    last = st.analyses[-1] if st.analyses else None
    out["feedback"] = [feedback_json(f) for f in session.scalars(
        select(Feedback).where(Feedback.analysis_id == last.id).order_by(Feedback.at))] if last else []
    out["context"], out["priors"] = dicom_context(st), priors(session, st)
    sc = session.scalar(select(Screening).where(Screening.study_id == study_id)) if s.screening_on else None
    out["screening"] = screening_json(sc) if sc else None
    return out


# ---------- the patient and the request, from the DICOM header; earlier studies of the same patient ----------

GENERIC_PATIENT_IDS = {"", "0", "ANON", "ANONYMOUS", "UNKNOWN", "NONE", "NA", "N/A"}


@lru_cache(maxsize=1024)
def _dicom(orthanc_study_id: str, instance_id: str) -> tuple[dict, str]:
    """(display context, Orthanc patient id or "") for a study; DICOM headers never change, so it is cached."""
    tags = orthanc().instance_tags(instance_id)
    info = orthanc().study(orthanc_study_id)

    def age() -> str:
        a = str(tags.get("PatientAge") or "").strip().upper()
        if len(a) == 4 and a[:3].isdigit() and a[3] in "YMWD":
            n = int(a[:3])
            return f"{n} {dict(Y='y', M='mo', W='wk', D='d')[a[3]]}"
        born, seen = str(tags.get("PatientBirthDate") or ""), str(tags.get("StudyDate") or "")
        if len(born) == 8 and len(seen) == 8 and born.isdigit() and seen.isdigit():
            years = int(seen[:4]) - int(born[:4]) - ((seen[4:] < born[4:]) and 1 or 0)
            return f"{years} y" if 0 <= years < 130 else ""
        return ""

    def date(v: object) -> str:
        v = str(v or "")
        return f"{v[:4]}-{v[4:6]}-{v[6:8]}" if len(v) == 8 and v.isdigit() else ""

    sex = {"M": "Male", "F": "Female", "O": "Other"}.get(str(tags.get("PatientSex") or "").upper(), "")
    history = next((str(tags[k]) for k in ("AdditionalPatientHistory", "ReasonForTheRequestedProcedure",
                                           "RequestedProcedureDescription", "AdmittingDiagnosesDescription")
                    if str(tags.get(k) or "").strip()), "")
    ctx = {"age": age(), "sex": sex, "study_date": date(tags.get("StudyDate")),
           "description": str(tags.get("StudyDescription") or ""), "body_part": str(tags.get("BodyPartExamined") or ""),
           "view": str(tags.get("ViewPosition") or ""), "history": history[:500],
           "accession": str(tags.get("AccessionNumber") or "")[:64]}
    pid = str(tags.get("PatientID") or "").strip()
    patient = info.get("ParentPatient", "") if pid.upper() not in GENERIC_PATIENT_IDS else ""
    return ctx, patient


def dicom_context(st: Study) -> dict:
    try:
        return _dicom(st.orthanc_study_id, st.orthanc_instance_id)[0]
    except Exception:  # noqa: BLE001 - the header is a nice-to-have; the study still opens without it
        return {}


def priors(session: Session, st: Study) -> list[dict]:
    """Other studies of the same patient that RadAI holds, newest first (for comparison)."""
    try:
        patient = _dicom(st.orthanc_study_id, st.orthanc_instance_id)[1]
        ids = [i for i in orthanc().patient_studies(patient) if i != st.orthanc_study_id] if patient else []
    except Exception:  # noqa: BLE001
        return []
    if not ids:
        return []
    rows = session.scalars(select(Study).where(Study.orthanc_study_id.in_(ids), Study.archived_at.is_(None))
                           .options(selectinload(Study.analyses), selectinload(Study.report))).all()
    out = [{**study_json(r), "study_date": dicom_context(r).get("study_date", "")} for r in rows]
    return sorted(out, key=lambda x: (x["study_date"] or x["created_at"]), reverse=True)[:12]


@app.post("/api/studies", status_code=201)
def upload_study(file: UploadFile = File(...), module: str = Form(""), session: Session = Depends(db),
                 user: str = Depends(signed_in)) -> dict:
    """An X-ray image or DICOM file, or a zip of a CT series. `module` picks the reader for headerless images."""
    st = store_xray(session, file, module)
    session.add(AuditEvent(study_id=st.id, actor=user or "anonymous", kind="uploaded",
                           payload={"filename": (file.filename or "")[:200], "module": st.module}))
    session.commit()
    return study_json(load_study(session, st.id))


def store_xray(session: Session, file: UploadFile, module: str = "") -> Study:
    """Image, DICOM or zipped DICOM series upload -> Orthanc -> study row -> analysis queued."""
    import zipfile

    limit = s.max_upload_mb * 1024 * 1024 * 20  # a CT series zip can be large
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, "Upload too large")
    if module and module not in modules.MODULES:
        raise HTTPException(422, f"Unknown module {module}")
    if zipfile.is_zipfile(io.BytesIO(data)):
        stored = store_dicoms(data)
        if not stored:
            raise HTTPException(422, "The zip contains no DICOM files")
        try:
            st = register(session, max(stored, key=stored.get), source="upload", module=module)
        except Unsupported as e:
            raise HTTPException(422, str(e)) from None
        queue_analysis(session, st)
        return st
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File exceeds {s.max_upload_mb} MB")
    try:
        im = imaging.decode(data)
    except imaging.DecodeError as e:
        raise HTTPException(422, str(e)) from None
    dicom = imaging.to_part10(data) if imaging.is_dicom(data) else imaging.to_dicom(
        im, f"{modules.MODULES.get(module or 'chest_xray', 'Chest X-ray')} (imported)",
        body_part="CHEST" if (module or "chest_xray") == "chest_xray" else "")
    stored = orthanc().store(dicom)
    try:
        st = register(session, stored["ParentStudy"], source="upload", module=module)
    except Unsupported as e:
        raise HTTPException(422, str(e)) from None
    queue_analysis(session, st)
    return st


def store_dicoms(data: bytes) -> dict[str, int]:
    """Store every DICOM file in a zip (or one DICOM file) in Orthanc: {orthanc study id: files stored}."""
    import zipfile

    out: dict[str, int] = {}

    def put(blob: bytes) -> None:
        if imaging.is_dicom(blob):
            sid = orthanc().store(imaging.to_part10(blob))["ParentStudy"]
            out[sid] = out.get(sid, 0) + 1

    if zipfile.is_zipfile(io.BytesIO(data)):
        try:  # one request for the whole zip (a CT part holds 100+ files; one request each took ~1 s per file)
            for r in orthanc().store_zip(data):
                if r.get("ParentStudy"):
                    out[r["ParentStudy"]] = out.get(r["ParentStudy"], 0) + 1
            if out:
                return out
        except Exception:  # noqa: BLE001 - e.g. non-DICOM files in the zip: fall back to file by file
            traceback.print_exc()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                if not name.endswith("/"):
                    put(z.read(name))
    else:
        put(data)
    return out


PART_LIMIT_MB = 30  # Cloud Run caps an HTTP/1 request at 32 MiB; the web app sends parts of at most 24 MB


@app.post("/api/studies/parts")
def upload_part(file: UploadFile = File(...)) -> dict:
    """One part of a study too large for a single request (a zip of some of its DICOM files, or one DICOM file).
    Stored in Orthanc only; call /api/studies/from-parts once every part is in."""
    data = file.file.read(PART_LIMIT_MB * 1024 * 1024 + 1)
    if len(data) > PART_LIMIT_MB * 1024 * 1024:
        raise HTTPException(413, f"A part may be at most {PART_LIMIT_MB} MB")
    stored = store_dicoms(data)
    if not stored:
        raise HTTPException(422, "This part contains no DICOM files")
    return {"studies": stored, "stored": sum(stored.values())}


class FromParts(BaseModel):
    orthanc_study_id: str
    module: str = ""


@app.post("/api/studies/from-parts", status_code=201)
def study_from_parts(body: FromParts, session: Session = Depends(db), user: str = Depends(signed_in)) -> dict:
    """Register a study whose files were uploaded in parts, and queue its analysis once."""
    if body.module and body.module not in modules.MODULES:
        raise HTTPException(422, f"Unknown module {body.module}")
    try:
        orthanc().study(body.orthanc_study_id)
    except Exception:  # noqa: BLE001
        raise HTTPException(404, "No such study in the PACS: upload its parts first") from None
    try:
        st = register(session, body.orthanc_study_id, source="upload", module=body.module)
    except Unsupported as e:
        raise HTTPException(422, str(e)) from None
    if not st.analyses:
        session.add(AuditEvent(study_id=st.id, actor=user or "anonymous", kind="uploaded",
                               payload={"parts": True, "module": st.module}))
        session.commit()
        queue_analysis(session, st)
    return study_json(load_study(session, st.id))


class Unsupported(Exception):
    """A study no CarePlix module reads (a nuclear medicine scan, an abdominal CT, an MRI...)."""


def register(session: Session, orthanc_study_id: str, source: str, module: str = "") -> Study:
    """A study row for an Orthanc study. Raises Unsupported when no module reads it and none was chosen."""
    existing = session.scalar(select(Study).where(Study.orthanc_study_id == orthanc_study_id))
    if existing:
        return existing
    o = orthanc()
    info = o.study(orthanc_study_id)
    inst, modality = o.first_image_instance(orthanc_study_id)
    tags = info.get("MainDicomTags", {})
    if not module:
        ser = (o.series(orthanc_study_id) or [{}])[0].get("MainDicomTags", {})
        what = (ser.get("Modality", modality), ser.get("BodyPartExamined", ""), ser.get("SeriesDescription", ""),
                ser.get("ProtocolName", ""), tags.get("StudyDescription", ""))
        module = modules.detect(*what)
        if module == "unknown":
            raise Unsupported(modules.unsupported(*what))
    if modality == "CT" and module in ("head_ct", "chest_ct"):  # show the middle slice in patient order
        ordered = ct_slices(orthanc_study_id)
        if ordered:
            inst = ordered[len(ordered) // 2]
    st = Study(orthanc_study_id=orthanc_study_id, orthanc_instance_id=inst,
               study_instance_uid=tags.get("StudyInstanceUID", ""),
               label=(tags.get("StudyDescription") or modules.MODULES.get(module, "Chest X-ray"))[:200],
               modality=modality, source=source, module=module)
    session.add(st)
    session.commit()
    return st


@lru_cache(maxsize=32)
def _instance_image(instance_id: str):
    """The decoded display image of an Orthanc instance (instances never change, so it is cached)."""
    return imaging.decode(orthanc().instance_file(instance_id))


@lru_cache(maxsize=512)
def _rendered(instance_id: str, side: int, fmt: str) -> bytes:
    im = _instance_image(instance_id).copy()
    im.thumbnail((side, side))
    buf = io.BytesIO()
    if fmt == "JPEG":
        im.convert("L").save(buf, format="JPEG", quality=82)
    else:
        im.convert("L").save(buf, format="PNG")
    return buf.getvalue()


def _image_response(study_id: str, session: Session, side: int, fmt: str) -> Response:
    st = load_study(session, study_id)
    try:
        data = _rendered(st.orthanc_instance_id, side, fmt)
    except imaging.DecodeError as e:
        raise HTTPException(422, str(e)) from None
    return Response(data, media_type="image/jpeg" if fmt == "JPEG" else "image/png",
                    headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/studies/{study_id}/image")
def study_image(study_id: str, session: Session = Depends(db)) -> Response:
    return _image_response(study_id, session, 2048, "PNG")


@app.get("/api/studies/{study_id}/thumb")
def study_thumb(study_id: str, size: int = 160, session: Session = Depends(db)) -> Response:
    """A small JPEG preview for lists and the inspector (size 64-640 px on the long side)."""
    return _image_response(study_id, session, max(64, min(size, 640)), "JPEG")


@lru_cache(maxsize=64)
def ct_slices(orthanc_study_id: str) -> tuple[str, ...]:
    """Instance ids of a study's CT series in the CT service's slice order, so slice n here is slice n in every
    finding: the largest series (the one it reads), sorted along the slice normal, feet to head (ct/app/series.py)."""
    import numpy as np

    o = orthanc()
    sers = o.series(orthanc_study_id)
    if not sers:
        return ()
    items = []
    for inst in o.series_instances(sers[0]["ID"]):
        tags = inst.get("MainDicomTags", {})
        try:
            pos = np.array([float(v) for v in tags["ImagePositionPatient"].split("\\")])
            iop = np.array([float(v) for v in tags["ImageOrientationPatient"].split("\\")])
        except (KeyError, ValueError):
            continue
        items.append((inst["ID"], pos, iop))
    if not items:
        return tuple(sers[0]["Instances"])
    normal = np.cross(items[0][2][:3], items[0][2][3:])
    items.sort(key=lambda it: float(np.dot(normal, it[1])))
    return tuple(i for i, _, _ in items)


CT_WINDOW_SETS = {"chest_ct": ["lung", "soft", "bone"], "head_ct": ["brain", "subdural", "bone"]}


@app.get("/api/studies/{study_id}/slices")
def study_slices(study_id: str, session: Session = Depends(db)) -> dict:
    """How many slices a CT study has in reading order, the one shown first, and its windows."""
    st = load_study(session, study_id)
    if st.modality != "CT" or st.module not in CT_WINDOW_SETS:
        return {"count": 0, "start": 0, "windows": []}
    ids = ct_slices(st.orthanc_study_id)
    start = ids.index(st.orthanc_instance_id) if st.orthanc_instance_id in ids else len(ids) // 2
    return {"count": len(ids), "start": start, "windows": CT_WINDOW_SETS[st.module]}


@lru_cache(maxsize=1024)
def _ct_slice(instance_id: str, window: str, side: int) -> bytes:
    im = imaging.decode_ct(orthanc().instance_file(instance_id), window)
    im.thumbnail((side, side))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


@app.get("/api/studies/{study_id}/slices/{n}")
def study_slice(study_id: str, n: int, window: str = "soft", size: int = 1024, session: Session = Depends(db)) -> Response:
    """Slice n (feet to head, the numbering every CT finding uses) in a Hounsfield window."""
    st = load_study(session, study_id)
    ids = ct_slices(st.orthanc_study_id) if st.modality == "CT" else ()
    if not 0 <= n < len(ids):
        raise HTTPException(404, "No such slice")
    if window not in imaging.CT_WINDOWS:
        raise HTTPException(422, f"Window is one of {', '.join(imaging.CT_WINDOWS)}")
    try:
        data = _ct_slice(ids[n], window, max(64, min(size, 2048)))
    except imaging.DecodeError as e:
        raise HTTPException(422, str(e)) from None
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/analyses/{analysis_id}/heatmap")
def heatmap(analysis_id: str, session: Session = Depends(db)) -> Response:
    a = session.get(Analysis, analysis_id)
    if not a or not a.heatmap or not (present.public(a.result) or {}).get("heatmap_source"):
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


class Lane:
    """One analysis at a time per lane on an instance. X-rays run their models in this process; CT studies wait on
    the CT service, so a 20-minute chest CT must not hold up the X-rays queued behind it. Each self-invoked analysis
    holds one of the instance's request slots until it finishes: at most two per lane, so a batch of imports never
    takes the slots readers need (8 per instance)."""

    def __init__(self) -> None:
        self.lock, self.slots = threading.Lock(), threading.BoundedSemaphore(2)


LANES = {"ct": Lane(), "xray": Lane()}


def lane(analysis_id: str) -> Lane:
    with SessionLocal() as session:
        a = session.get(Analysis, analysis_id)
        module = a.study.module if a is not None and a.study is not None else ""
    return LANES["ct" if module in ("head_ct", "chest_ct") else "xray"]


def submit(analysis_id: str) -> None:
    if s.self_url:
        threading.Thread(target=_self_invoke, args=(analysis_id,), daemon=True,
                         name=f"radai-invoke-{analysis_id}").start()
    else:
        WORKERS.submit(run_analysis_safe, analysis_id)


def _self_invoke(analysis_id: str) -> None:
    """Ask this service, through its own URL, to run the analysis inside that request (see Settings.self_url)."""
    import logging

    import httpx

    try:
        with lane(analysis_id).slots:  # wait for a slot first, so the ID token is fresh when the request goes
            headers = {}
            if s.self_auth == "google":
                from .gcp import audience, id_token

                headers["Authorization"] = f"Bearer {id_token(audience(s.self_url))}"
            r = httpx.post(f"{s.self_url.rstrip('/')}/api/internal/analyses/{analysis_id}/run", headers=headers,
                           timeout=httpx.Timeout(3600, connect=20))
        r.raise_for_status()
    except (httpx.ConnectError, httpx.HTTPStatusError):  # never reached the handler: run it here instead
        logging.getLogger("radai").exception("self-invoke failed for %s; running in this process", analysis_id)
        WORKERS.submit(_run_if_queued, analysis_id)
    except Exception:  # noqa: BLE001 - e.g. a read timeout: the handler is (or was) running it; don't run twice
        logging.getLogger("radai").exception("self-invoke for %s ended without a response", analysis_id)


def _run_if_queued(analysis_id: str) -> str:
    with lane(analysis_id).lock:
        with SessionLocal() as session:
            a = session.get(Analysis, analysis_id)
            if a is None or a.status != "queued":
                return a.status if a else "missing"
        run_analysis_safe(analysis_id)
        with SessionLocal() as session:
            return session.get(Analysis, analysis_id).status


@app.post("/api/internal/analyses/{analysis_id}/run")
def run_analysis_request(analysis_id: str) -> dict:
    """Runs one queued analysis inside this request (up to the service's request timeout), so Cloud Run keeps the
    instance busy for as long as a 25-minute chest CT takes. A second call for the same analysis does nothing."""
    return {"analysis_id": analysis_id, "status": _run_if_queued(analysis_id)}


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
            module = st.module or "chest_xray"
            images: dict = {}
            if module in ("head_ct", "chest_ct"):
                from .engine import multi

                ser = o.series(st.orthanc_study_id)[0]
                tags = ser.get("MainDicomTags", {})
                result = multi.analyze_ct(module, ser["ID"],
                                          {"description": tags.get("SeriesDescription", ""),
                                           "instances": len(ser["Instances"])},
                                          lambda: o.series_archive(ser["ID"]))
            elif module == "msk_xray":
                from .engine import multi

                raw = o.instance_file(st.orthanc_instance_id)
                result = multi.analyze_msk(imaging.decode(raw), raw)
            else:
                raw = o.instance_file(st.orthanc_instance_id)
                im = imaging.decode(raw)
                result, images = analyze(im)
            if "heatmap" in images:
                a.heatmap = imaging.png_bytes(images["heatmap"])
            if s.write_back_to_pacs and "overlay" in images:  # evidence map back into the PACS study
                try:
                    from .orthanc import EVIDENCE_SERIES

                    if o.ai_series(st.orthanc_study_id):  # one evidence map per study: a re-run adds no copies
                        result["pacs_writeback"] = "already stored"
                    else:
                        tags = o.instance_tags(st.orthanc_instance_id)
                        sc = imaging.secondary_capture(
                            images["overlay"], st.study_instance_uid, tags.get("PatientID", ""),
                            tags.get("PatientName", ""), EVIDENCE_SERIES)
                        result["pacs_series"] = o.store(sc).get("ParentSeries")
                        result["pacs_writeback"] = True
                except Exception as e:  # noqa: BLE001
                    result["pacs_writeback"] = f"failed: {type(e).__name__}"
            a.result = result
            a.status = "completed"
            session.add(AuditEvent(study_id=st.id, kind="analysis_completed", payload={
                "analysis_id": a.id, "module": module, "triage": result.get("triage"), "audit": result.get("audit"),
                "flagged": [f["name"] for f in result.get("findings") or [] if f.get("flag")],
                "tb": {k: (result.get("tb") or {}).get(k) for k in ("model", "call", "score", "threshold",
                                                                     "validated", "version")}}))
            suggest_followups(session, st, module, result)
            if result.get("report"):
                rep = session.get(Report, st.id)
                if rep is None:
                    session.add(Report(study_id=st.id, text=result["report"], status="draft", source="ai"))
                elif rep.status == "draft":
                    rep.text, rep.source = result["report"], "ai"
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
    source: str = ""  # ai | template | manual: what the text started from (the print footer says AI only for ai)


@app.put("/api/studies/{study_id}/report")
def save_report(study_id: str, body: ReportIn, session: Session = Depends(db), user: str = Depends(signed_in)) -> dict:
    st = load_study(session, study_id)
    reviewer = user or body.reviewer.strip()[:120]  # signed in: the account signs, not a typed name
    if st.report and st.report.status == "reviewed":
        raise HTTPException(409, "This report is signed and final: add an addendum instead")
    if body.status not in ("draft", "reviewed"):
        raise HTTPException(422, "status must be draft or reviewed")
    if body.status == "reviewed" and not reviewer:
        raise HTTPException(422, "A reviewer name is required to mark a report reviewed")
    rep = st.report or Report(study_id=st.id)
    import hashlib

    rep.text, rep.status, rep.reviewer = body.text[:20000], body.status, reviewer
    if body.source in ("ai", "template", "manual"):
        rep.source = body.source
    if body.status == "reviewed":
        rep.signed_at = now()
    session.add(rep)
    session.add(AuditEvent(study_id=st.id, actor=reviewer or "anonymous",
                           kind="report_reviewed" if body.status == "reviewed" else "report_saved",
                           payload={"text_sha256": hashlib.sha256(rep.text.encode()).hexdigest(),
                                    "length": len(rep.text)}))
    session.commit()
    return get_study(study_id, session)


class AddendumIn(BaseModel):
    text: str
    by: str = ""


@app.post("/api/studies/{study_id}/report/addenda", status_code=201)
def add_addendum(study_id: str, body: AddendumIn, session: Session = Depends(db),
                 user: str = Depends(signed_in)) -> dict:
    """Correct or add to a signed report. The signed text stays as it was; the addendum is signed and dated."""
    import hashlib

    st = load_study(session, study_id)
    by, text = user or body.by.strip()[:120], body.text.strip()[:5000]
    if not st.report or st.report.status != "reviewed":
        raise HTTPException(409, "Only a signed report takes addenda: edit the draft instead")
    if not by:
        raise HTTPException(422, "Name the person signing the addendum")
    if not text:
        raise HTTPException(422, "The addendum is empty")
    st.report.addenda = [*(st.report.addenda or []), {"text": text, "by": by, "at": now().isoformat()}]
    session.add(AuditEvent(study_id=st.id, actor=by, kind="report_addendum",
                           payload={"text_sha256": hashlib.sha256(text.encode()).hexdigest(), "length": len(text),
                                    "number": len(st.report.addenda)}))
    session.commit()
    return get_study(study_id, session)


# ---------- the radiologist's verdict on each AI output ----------

def feedback_json(f: Feedback) -> dict:
    return {"item": f.item, "verdict": f.verdict, "note": f.note, "reader": f.reader, "at": f.at.isoformat()}


class FeedbackIn(BaseModel):
    item: str
    verdict: str  # agree | disagree | "" to clear
    note: str = ""
    reader: str = ""


@app.put("/api/studies/{study_id}/feedback")
def put_feedback(study_id: str, body: FeedbackIn, session: Session = Depends(db),
                 user: str = Depends(signed_in)) -> dict:
    """Agree or disagree with one AI output (the priority, or a finding) of the latest analysis."""
    st = load_study(session, study_id)
    reader, item = user or body.reader.strip()[:120], body.item.strip()[:160]
    if body.verdict not in ("agree", "disagree", ""):
        raise HTTPException(422, "verdict must be agree, disagree or empty")
    if not reader:
        raise HTTPException(422, "Name the reader")
    if not item:
        raise HTTPException(422, "Say which AI output this is about")
    last = st.analyses[-1] if st.analyses else None
    if not last or last.status != "completed":
        raise HTTPException(409, "The AI has not finished reading this study")
    f = session.scalar(select(Feedback).where(Feedback.analysis_id == last.id, Feedback.item == item,
                                              Feedback.reader == reader))
    if body.verdict:
        f = f or Feedback(study_id=st.id, analysis_id=last.id, item=item, reader=reader)
        f.verdict, f.note = body.verdict, body.note.strip()[:1000]
        session.add(f)
    elif f:
        session.delete(f)
    session.add(AuditEvent(study_id=st.id, actor=reader, kind="ai_feedback",
                           payload={"analysis_id": last.id, "item": item, "verdict": body.verdict or "cleared",
                                    "note": body.note.strip()[:300]}))
    session.commit()
    return {"feedback": [feedback_json(x) for x in session.scalars(
        select(Feedback).where(Feedback.analysis_id == last.id).order_by(Feedback.at))]}


@app.get("/api/feedback")
def feedback_summary(session: Session = Depends(db)) -> dict:
    """How often readers agreed with the AI in use, by exam and by output (feeds the Accuracy page)."""
    rows = session.execute(select(Study.module, Feedback.item, Feedback.verdict, Feedback.study_id, Feedback.reader)
                           .join(Study, Study.id == Feedback.study_id)).all()
    modules: dict[str, dict] = {}
    items: dict[tuple[str, str], dict] = {}
    for module, item, verdict, sid, reader in rows:
        m = modules.setdefault(module or "chest_xray", {"agree": 0, "disagree": 0, "studies": set(), "readers": set()})
        m[verdict] = m.get(verdict, 0) + 1
        m["studies"].add(sid)
        m["readers"].add(reader)
        i = items.setdefault((module or "chest_xray", item), {"agree": 0, "disagree": 0})
        i[verdict] = i.get(verdict, 0) + 1
    return {"modules": {k: {**v, "studies": len(v["studies"]), "readers": len(v["readers"])} for k, v in modules.items()},
            "items": [{"module": k[0], "item": k[1], **v} for k, v in sorted(items.items())]}


# ---------- critical results: who was told, how and when ----------

def communications(session: Session, study_id: str) -> list[dict]:
    rows = session.scalars(select(AuditEvent).where(AuditEvent.study_id == study_id,
                                                    AuditEvent.kind == "critical_result_communicated")
                           .order_by(AuditEvent.at)).all()
    return [{"at": r.at.isoformat(), "by": r.actor, **r.payload} for r in rows]


class CommunicationIn(BaseModel):
    to: str
    role: str = ""
    method: str = "phone"
    note: str = ""
    by: str = ""


@app.post("/api/studies/{study_id}/communications", status_code=201)
def add_communication(study_id: str, body: CommunicationIn, session: Session = Depends(db),
                      user: str = Depends(signed_in)) -> dict:
    """Record that a critical or unexpected result was passed on to the care team (closed-loop communication)."""
    st = load_study(session, study_id)
    by, to = user or body.by.strip()[:120], body.to.strip()[:120]
    if not by:
        raise HTTPException(422, "Name the person who passed the result on")
    if not to:
        raise HTTPException(422, "Say who was told")
    if body.method not in ("phone", "in person", "secure message", "other"):
        raise HTTPException(422, "method must be phone, in person, secure message or other")
    session.add(AuditEvent(study_id=st.id, actor=by, kind="critical_result_communicated",
                           payload={"to": to, "role": body.role.strip()[:80], "method": body.method,
                                    "note": body.note.strip()[:1000]}))
    session.commit()
    return {"communications": communications(session, study_id)}


class ArchiveIn(BaseModel):
    reason: str


@app.post("/api/studies/{study_id}/archive")
def archive_study(study_id: str, body: ArchiveIn, session: Session = Depends(db),
                  user: str = Depends(signed_in)) -> dict:
    """Take a study off the worklist (a duplicate, a test or a wrong-patient study). Nothing is deleted: the images,
    AI results, report and audit trail stay, and the study can be restored."""
    st = load_study(session, study_id)
    reason = body.reason.strip()[:200]
    if not reason:
        raise HTTPException(422, "Say why the study is being removed")
    if st.archived_at is None:
        st.archived_at, st.archive_reason = now(), reason
        session.add(AuditEvent(study_id=st.id, actor=user or "anonymous", kind="archived", payload={"reason": reason}))
        session.commit()
    return study_json(load_study(session, study_id))


@app.post("/api/studies/{study_id}/restore")
def restore_study(study_id: str, session: Session = Depends(db), user: str = Depends(signed_in)) -> dict:
    st = load_study(session, study_id)
    if st.archived_at is not None:
        st.archived_at, st.archive_reason = None, ""
        session.add(AuditEvent(study_id=st.id, actor=user or "anonymous", kind="restored", payload={}))
        session.commit()
    return study_json(load_study(session, study_id))


@app.get("/api/studies/{study_id}/audit")
def study_audit(study_id: str, session: Session = Depends(db)) -> list[dict]:
    load_study(session, study_id)
    rows = session.scalars(select(AuditEvent).where(AuditEvent.study_id == study_id).order_by(AuditEvent.at)).all()
    internal = present.is_internal()
    return [{"at": r.at.isoformat(), "kind": r.kind,
             "actor": r.actor if internal or r.actor != "engine" else "CarePlix AI",
             # every entry is shown; for a customer, only model names and traces are left out of its details
             "payload": r.payload if internal else {k: v for k, v in (r.payload or {}).items() if k not in MODEL_KEYS}}
            for r in rows]


MODEL_KEYS = {"audit", "tb", "triage", "flagged", "error", "model", "reader"}


# ---------- Screen (Phase 2, off by default): symptoms, risk groups and coughs, on a phone ----------

def screening_on() -> None:
    if not s.screening_on:
        raise HTTPException(404, "Community screening is parked for Phase 2")


class ScreeningIn(BaseModel):
    site: str = ""
    person_ref: str = ""
    collected_by: str = ""
    age: int | None = None
    sex: str = ""
    consent: bool = False
    symptoms: dict = {}
    risks: dict = {}


def clean_intake(b: ScreeningIn) -> dict:
    if not b.consent:
        raise HTTPException(422, "Record the person's consent before screening")
    if b.age is not None and not 0 <= b.age <= 120:
        raise HTTPException(422, "Age must be between 0 and 120")
    sy = {k: bool(v) for k, v in b.symptoms.items() if k in screen.SYMPTOMS}
    weeks = b.symptoms.get("cough_weeks")
    if weeks not in (None, ""):
        try:
            sy["cough_weeks"] = max(0.0, min(520.0, float(weeks)))
        except (TypeError, ValueError):
            raise HTTPException(422, "Cough weeks must be a number") from None
    rk = {k: bool(v) for k, v in b.risks.items() if k in screen.RISKS}
    return {"age": b.age, "sex": b.sex if b.sex in ("male", "female", "other") else "", "consent": True,
            "symptoms": sy, "risks": rk}


def screening_json(sc: Screening) -> dict:
    return {"id": sc.id, "created_at": sc.created_at.isoformat(), "updated_at": sc.updated_at.isoformat(),
            "site": sc.site, "person_ref": sc.person_ref, "collected_by": sc.collected_by, "intake": sc.intake,
            "cough": sc.cough or None, "result": sc.result, "study_id": sc.study_id, "has_audio": bool(sc.cough_mime)}


def load_screening(session: Session, screening_id: str) -> Screening:
    sc = session.get(Screening, screening_id)
    if not sc:
        raise HTTPException(404, "Screening not found")
    return sc


def audit_screening(session: Session, sc: Screening, kind: str, payload: dict, actor: str = "engine") -> None:
    session.add(AuditEvent(screening_id=sc.id, study_id=sc.study_id, actor=actor[:120] or "engine", kind=kind,
                           payload=payload))


def _embeddings(sc: Screening):
    import numpy as np

    return np.load(io.BytesIO(sc.cough_embeddings)) if sc.cough_embeddings else None


@app.get("/api/screenings", dependencies=[Depends(screening_on)])
def list_screenings(session: Session = Depends(db)) -> list[dict]:
    rows = session.scalars(select(Screening).order_by(Screening.created_at.desc()).limit(200)).all()
    return [screening_json(r) for r in rows]


@app.post("/api/screenings", status_code=201, dependencies=[Depends(screening_on)])
def create_screening(body: ScreeningIn, session: Session = Depends(db), user: str = Depends(signed_in)) -> dict:
    intake = clean_intake(body)
    sc = Screening(site=body.site[:120], person_ref=body.person_ref[:64],
                   collected_by=(body.collected_by.strip() or user)[:120],
                   intake=intake, cough={})
    sc.result = screen.decide(intake, None)
    session.add(sc)
    session.flush()
    audit_screening(session, sc, "screening_created", {"decision": sc.result["decision"],
                                                       "reasons": sc.result["reasons"]}, user or body.collected_by)
    screening_followups(session, sc)
    session.commit()
    return screening_json(sc)


@app.get("/api/screenings/{screening_id}", dependencies=[Depends(screening_on)])
def get_screening(screening_id: str, session: Session = Depends(db)) -> dict:
    sc = load_screening(session, screening_id)
    out = screening_json(sc)
    if sc.study_id:
        st = session.scalar(select(Study).where(Study.id == sc.study_id)
                            .options(selectinload(Study.analyses), selectinload(Study.report)))
        out["study"] = study_json(st) if st else None
    return out


@app.put("/api/screenings/{screening_id}", dependencies=[Depends(screening_on)])
def update_screening(screening_id: str, body: ScreeningIn, session: Session = Depends(db),
                     user: str = Depends(signed_in)) -> dict:
    """Health worker corrects the answers; cough heads that use clinical inputs are re-scored."""
    sc = load_screening(session, screening_id)
    intake = clean_intake(body)
    sc.intake = intake
    sc.site, sc.person_ref, sc.collected_by = body.site[:120], body.person_ref[:64], body.collected_by[:120]
    emb = _embeddings(sc)
    if emb is not None:
        sc.cough = {**(sc.cough or {}), **screen.score_cough(emb, intake)}
    sc.result = screen.decide(intake, sc.cough or None)
    audit_screening(session, sc, "screening_updated", {"decision": sc.result["decision"],
                                                       "reasons": sc.result["reasons"]}, user or body.collected_by)
    screening_followups(session, sc)
    session.commit()
    return get_screening(screening_id, session)


def _read_audio(file: UploadFile) -> tuple[bytes, str]:
    import mimetypes

    data = file.file.read(s.max_audio_mb * 1024 * 1024 + 1)
    if len(data) > s.max_audio_mb * 1024 * 1024:
        raise HTTPException(413, f"Recording exceeds {s.max_audio_mb} MB")
    mime = (file.content_type or "application/octet-stream").split(";")[0]
    suffix = "." + file.filename.rsplit(".", 1)[-1] if file.filename and "." in file.filename else \
        (mimetypes.guess_extension(mime) or ".bin")
    return data, suffix


@app.post("/api/screenings/{screening_id}/cough", dependencies=[Depends(screening_on)])
def screening_cough(screening_id: str, file: UploadFile = File(...), session: Session = Depends(db)) -> dict:
    """Five solicited coughs -> quality gate -> HeAR -> cough heads -> updated suggestion."""
    import numpy as np

    from . import audio

    sc = load_screening(session, screening_id)
    data, suffix = _read_audio(file)
    try:
        res, emb = screen.run_cough(data, suffix, sc.intake)
    except audio.AudioError as e:
        raise HTTPException(422, str(e)) from None
    sc.cough_audio, sc.cough_mime, sc.cough = data, (file.content_type or "")[:64], res
    if emb is not None:
        buf = io.BytesIO()
        np.save(buf, emb.astype(np.float32))
        sc.cough_embeddings = buf.getvalue()
    else:
        sc.cough_embeddings = None
    sc.result = screen.decide(sc.intake, res)
    audit_screening(session, sc, "cough_analysed", {
        "audio_sha256": res["audio_sha256"], "quality_ok": res["quality"]["ok"], "coughs": res["quality"]["coughs"],
        "embedding": (res.get("embedding") or {}).get("state"), "primary": res.get("primary"),
        "counts_in_decision": res.get("counts_in_decision", False),
        "scores": {k: v.get("score") for k, v in (res.get("models") or {}).items()},
        "decision": sc.result["decision"]})
    session.commit()
    return get_screening(screening_id, session)


@app.get("/api/screenings/{screening_id}/cough-audio", dependencies=[Depends(screening_on)])
def screening_cough_audio(screening_id: str, session: Session = Depends(db)) -> Response:
    sc = load_screening(session, screening_id)
    if not sc.cough_audio:
        raise HTTPException(404, "No cough recording")
    return Response(sc.cough_audio, media_type=sc.cough_mime or "application/octet-stream",
                    headers={"Cache-Control": "private, max-age=3600"})


@app.post("/api/screenings/interview", dependencies=[Depends(screening_on)])
def screening_interview(file: UploadFile = File(...)) -> dict:
    """The person answers aloud in their own language; Gemini fills the form for the health worker to confirm.

    The recording is not stored. Nothing is saved until the health worker submits the form."""
    from . import audio
    from .models import gemini

    data, suffix = _read_audio(file)
    try:
        wav = audio.wav_bytes(audio.decode(data, suffix))
    except audio.AudioError as e:
        raise HTTPException(422, str(e)) from None
    try:
        return gemini.symptom_interview(wav)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Speech reader unavailable: {type(e).__name__}") from None


@app.post("/api/screenings/{screening_id}/xray", status_code=201, dependencies=[Depends(screening_on)])
def screening_xray(screening_id: str, file: UploadFile = File(...), session: Session = Depends(db)) -> dict:
    """Step 2: the person's chest X-ray, linked to their screening record and analysed by the X-ray engine."""
    sc = load_screening(session, screening_id)
    st = store_xray(session, file)
    sc.study_id = st.id
    audit_screening(session, sc, "xray_linked", {"study_id": st.id})
    for f in session.scalars(select(FollowUp).where(FollowUp.screening_id == sc.id, FollowUp.kind == "chest_xray",
                                                    FollowUp.status.in_(("suggested", "open")))).all():
        f.status, f.result, f.study_id = "done", f"Chest X-ray taken (study {st.id})", st.id
    session.commit()
    return get_screening(screening_id, session)


@app.get("/api/screenings/{screening_id}/audit", dependencies=[Depends(screening_on)])
def screening_audit(screening_id: str, session: Session = Depends(db)) -> list[dict]:
    load_screening(session, screening_id)
    rows = session.scalars(select(AuditEvent).where(AuditEvent.screening_id == screening_id)
                           .order_by(AuditEvent.at)).all()
    return [{"at": r.at.isoformat(), "actor": r.actor, "kind": r.kind, "payload": r.payload} for r in rows]


# ---------- Track: follow-ups the engine suggests and people accept, complete or dismiss ----------

def _add_followups(session: Session, items: list[dict], study_id: str | None, screening_id: str | None) -> None:
    from datetime import timedelta

    for it in items:
        dup = session.scalar(select(FollowUp).where(FollowUp.kind == it["kind"],
                                                    FollowUp.status.in_(("suggested", "open")),
                                                    FollowUp.study_id == study_id if study_id else
                                                    FollowUp.screening_id == screening_id))
        if dup:
            continue
        f = FollowUp(kind=it["kind"], title=it["title"][:200], reason=it["reason"], urgency=it["urgency"],
                     due_at=now() + timedelta(days=it["due_days"]), study_id=study_id, screening_id=screening_id,
                     source=it["source"])
        session.add(f)
        session.add(AuditEvent(study_id=study_id, screening_id=screening_id, kind="followup_suggested",
                               payload={"kind": it["kind"], "title": it["title"], "rule": it["source"].get("rule")}))


def suggest_followups(session: Session, st: Study, module: str, result: dict) -> None:
    sc = session.scalar(select(Screening).where(Screening.study_id == st.id))
    _add_followups(session, track.suggest(module, result), st.id, sc.id if sc else None)


def screening_followups(session: Session, sc: Screening) -> None:
    session.flush()
    if not sc.study_id:
        _add_followups(session, track.from_screening(sc.result or {}), None, sc.id)


def followup_json(f: FollowUp) -> dict:
    return {"id": f.id, "kind": f.kind, "title": f.title, "reason": f.reason, "urgency": f.urgency,
            "status": f.status, "owner": f.owner, "result": f.result, "study_id": f.study_id,
            "screening_id": f.screening_id, "created_at": f.created_at.isoformat(),
            "source": f.source if present.is_internal() else {k: v for k, v in (f.source or {}).items() if k != "model"},
            "due_at": f.due_at.isoformat() if f.due_at else None,
            "overdue": bool(f.due_at and f.status in ("suggested", "open") and f.due_at < now())}


@app.get("/api/followups")
def list_followups(status: str = "", session: Session = Depends(db)) -> list[dict]:
    q = select(FollowUp).order_by(FollowUp.due_at.asc().nulls_last()).limit(500)
    if not s.screening_on:
        q = q.where(FollowUp.study_id.is_not(None))
    if status:
        q = q.where(FollowUp.status.in_(status.split(",")))
    return [followup_json(f) for f in session.scalars(q).all()]


class FollowUpNew(BaseModel):
    study_id: str
    title: str
    reason: str = ""
    urgency: str = "routine"
    due_days: int = 30
    owner: str = ""


@app.post("/api/followups", status_code=201)
def recommend_followup(body: FollowUpNew, session: Session = Depends(db), user: str = Depends(signed_in)) -> dict:
    """A radiologist's own follow-up recommendation for a study. It starts open, owned by the person who made it."""
    from datetime import timedelta

    st = load_study(session, body.study_id)
    owner, title = user or body.owner.strip()[:120], body.title.strip()[:200]
    if not owner:
        raise HTTPException(422, "Name the person recommending this")
    if not title:
        raise HTTPException(422, "Say what should happen next")
    if body.urgency not in ("urgent", "soon", "routine"):
        raise HTTPException(422, "urgency must be urgent, soon or routine")
    f = FollowUp(kind="radiologist", title=title, reason=body.reason.strip()[:2000], urgency=body.urgency,
                 due_at=now() + timedelta(days=max(0, min(body.due_days, 3650))), status="open", owner=owner,
                 study_id=st.id, source={"rule": "radiologist recommendation", "by": owner})
    session.add(f)
    session.add(AuditEvent(study_id=st.id, actor=owner, kind="followup_recommended",
                           payload={"title": title, "urgency": body.urgency, "due_days": body.due_days}))
    session.commit()
    return followup_json(f)


class FollowUpIn(BaseModel):
    status: str
    owner: str = ""
    result: str = ""


@app.put("/api/followups/{followup_id}")
def update_followup(followup_id: str, body: FollowUpIn, session: Session = Depends(db),
                    user: str = Depends(signed_in)) -> dict:
    f = session.get(FollowUp, followup_id)
    if not f:
        raise HTTPException(404, "Follow-up not found")
    if body.status not in ("open", "done", "dismissed", "suggested"):
        raise HTTPException(422, "status must be open, done or dismissed")
    owner = user or body.owner.strip()[:120]
    if not owner:
        raise HTTPException(422, "Name the person taking this action")
    f.status, f.owner, f.result = body.status, owner, body.result[:2000]
    session.add(AuditEvent(study_id=f.study_id, screening_id=f.screening_id, actor=owner,
                           kind=f"followup_{body.status}", payload={"followup_id": f.id, "kind": f.kind,
                                                                     "result": body.result[:300]}))
    session.commit()
    return followup_json(f)


# ---------- Model panel: every pre-trained reader's TB opinion beside its measured accuracy ----------

READER_INFO = {
    "medgemma-2-26b": ("MedGemma 2 26B-A4B", "medgemma_26b-q4"),
    "medgemma-2-e4b": ("MedGemma 2 E4B", "medgemma_e4b-q4"),
    "medgemma-1.5-4b": ("MedGemma 1.5 4B", "medgemma_1.5-4b-q4"),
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


@app.get("/api/panel", dependencies=[Depends(internal_only)])
def panel_readers() -> dict:
    """Readers that can be asked on demand, plus the measured accuracy of every engine on the held-out set."""
    readers = [{"id": r, "name": READER_INFO.get(r, (r, None))[0], "measured": _measured(READER_INFO.get(r, (r, None))[1])}
               for r in [x.strip() for x in s.medgemma_readers.split(",") if x.strip()] if "medgemma" in s.enabled]
    fixed = {k: _measured(k) for k in ("gemini", "xrv_abnormal", "tb_head_medsiglip", "tb_head_raddino", "tb_head_xrv",
                                       "medsiglip")}
    return {"readers": readers, "measured": fixed}


@app.post("/api/studies/{study_id}/panel/{reader}", status_code=202, dependencies=[Depends(internal_only)])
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
    except Unsupported as e:
        return {"status": "ignored", "detail": str(e)}
    if s.auto_analyze:
        queue_analysis(session, st)
    return {"status": "queued" if s.auto_analyze else "registered", "id": st.id}
