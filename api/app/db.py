"""PostgreSQL schema: studies (one per Orthanc study), analyses (one per model run) and reports."""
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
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
    study: Mapped[Study] = relationship(back_populates="report")


class AuditEvent(Base):
    """Append-only trail of what the engine and people did to a study (never updated or deleted by the app)."""
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    study_id: Mapped[str] = mapped_column(ForeignKey("studies.id", ondelete="CASCADE"), index=True)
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
