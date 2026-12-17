"""PostgreSQL schema: studies (one per Orthanc study), analyses (one per model run), reports with their addenda, the
radiologist's verdict on each AI finding, follow-ups, the audit trail, and Phase 2 screenings (phone)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, LargeBinary, String, Text, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from .config import get_settings


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Base(DeclarativeBase):
    pass


class Study(Base):
    __tablename__ = "studies"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    orthanc_study_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    orthanc_instance_id: Mapped[str] = mapped_column(String(64))
    study_instance_uid: Mapped[str] = mapped_column(String(128))
    label: Mapped[str] = mapped_column(String(200), default="Chest X-ray")
    modality: Mapped[str] = mapped_column(String(16), default="")
    source: Mapped[str] = mapped_column(String(16), default="upload")  # upload | pacs
    module: Mapped[str] = mapped_column(String(16), default="chest_xray")  # chest_xray|msk_xray|head_ct|chest_ct
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # Removed from the worklist (a duplicate, a test or a wrong-patient study): hidden, never deleted, restorable
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archive_reason: Mapped[str] = mapped_column(String(200), default="")
    analyses: Mapped[list[Analysis]] = relationship(back_populates="study", order_by="Analysis.created_at")
    report: Mapped[Report | None] = relationship(back_populates="study", uselist=False)


class Analysis(Base):
    __tablename__ = "analyses"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued|running|completed|failed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    heatmap: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)  # RGBA PNG
    study: Mapped[Study] = relationship(back_populates="analyses")


class Report(Base):
    __tablename__ = "reports"
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), primary_key=True)
    text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | reviewed
    reviewer: Mapped[str] = mapped_column(String(120), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A signed report is final: corrections are appended as addenda [{text, by, at}], never edited in place.
    addenda: Mapped[list] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(16), default="")  # ai | template | manual: what the text started from
    study: Mapped[Study] = relationship(back_populates="report")


class Feedback(Base):
    """A reader's verdict on one AI output of one analysis: agree or disagree, with an optional note.

    `item` is "priority" for the suggested priority, otherwise the finding's name. One row per reader per item;
    every change is also appended to the audit trail."""
    __tablename__ = "feedback"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
    analysis_id: Mapped[str] = mapped_column(String(32), index=True)
    item: Mapped[str] = mapped_column(String(160))
    verdict: Mapped[str] = mapped_column(String(16))  # agree | disagree
    note: Mapped[str] = mapped_column(Text, default="")
    reader: Mapped[str] = mapped_column(String(120))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class Screening(Base):
    """Phase 2 (off unless FEATURES=screening): one person screened by a health worker (symptoms, risk groups, solicited coughs).

    Pseudonymous by design: a programme reference, never a name or phone number."""
    __tablename__ = "screenings"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    site: Mapped[str] = mapped_column(String(120), default="")
    person_ref: Mapped[str] = mapped_column(String(64), default="")
    collected_by: Mapped[str] = mapped_column(String(120), default="")
    intake: Mapped[dict] = mapped_column(JSON, default=dict)  # age, sex, consent, symptoms, risks
    cough: Mapped[dict] = mapped_column(JSON, default=dict)   # quality, HeAR, cough heads
    result: Mapped[dict] = mapped_column(JSON, default=dict)  # the suggestion and its reasons
    cough_audio: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    cough_mime: Mapped[str] = mapped_column(String(64), default="")
    cough_embeddings: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)  # .npy
    study_id: Mapped[str | None] = mapped_column(ForeignKey("studies.id", ondelete="SET NULL"), nullable=True,
                                                 index=True)


class FollowUp(Base):
    """Track step: the next action for a person or study (sputum test, repeat CT, urgent neurosurgery review).

    The engine only ever SUGGESTS; a named person accepts it (status open), completes it with a result, or
    dismisses it."""
    __tablename__ = "followups"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(Text, default="")
    urgency: Mapped[str] = mapped_column(String(16), default="routine")  # urgent | soon | routine
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="suggested")  # suggested|open|done|dismissed
    owner: Mapped[str] = mapped_column(String(120), default="")
    result: Mapped[str] = mapped_column(Text, default="")
    study_id: Mapped[str | None] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), nullable=True,
                                                 index=True)
    screening_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    source: Mapped[dict] = mapped_column(JSON, default=dict)  # rule, model, version that suggested it


class AuditEvent(Base):
    """Append-only trail of what the engine and people did (never updated or deleted by the app)."""
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    study_id: Mapped[str | None] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True,
                                                 nullable=True)
    screening_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    actor: Mapped[str] = mapped_column(String(120), default="engine")
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)


engine = create_engine(get_settings().database_url, pool_pre_ping=True, future=True,
                       pool_size=get_settings().db_pool_size, max_overflow=1, pool_recycle=1800)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)
    with engine.begin() as c:  # additive migrations for databases created by earlier versions
        c.execute(text("ALTER TABLE analyses ADD COLUMN IF NOT EXISTS heatmap BYTEA"))
        c.execute(text("ALTER TABLE audit_events ADD COLUMN IF NOT EXISTS screening_id VARCHAR(32)"))
        c.execute(text("ALTER TABLE audit_events ALTER COLUMN study_id DROP NOT NULL"))
        c.execute(text("CREATE INDEX IF NOT EXISTS ix_audit_events_screening_id ON audit_events (screening_id)"))
        c.execute(text("ALTER TABLE studies ADD COLUMN IF NOT EXISTS module VARCHAR(16) DEFAULT 'chest_xray'"))
        c.execute(text("ALTER TABLE reports ADD COLUMN IF NOT EXISTS signed_at TIMESTAMPTZ"))
        c.execute(text("ALTER TABLE reports ADD COLUMN IF NOT EXISTS addenda JSON DEFAULT '[]'"))
        c.execute(text("ALTER TABLE studies ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ"))
        c.execute(text("ALTER TABLE reports ADD COLUMN IF NOT EXISTS source VARCHAR(16) DEFAULT ''"))
        c.execute(text("ALTER TABLE studies ADD COLUMN IF NOT EXISTS archive_reason VARCHAR(200) DEFAULT ''"))
