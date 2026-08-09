from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Tenant(Base, TimestampMixin):
    """A customer company. Root of the isolation boundary."""

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    plan: Mapped[str] = mapped_column(String(50), default="starter")

    users: Mapped[list["User"]] = relationship(back_populates="tenant")


class User(Base, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("email", name="uq_users_email"),)

    ROLES = ("owner", "recruiter", "viewer")

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[Optional[str]] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20), default="recruiter")
    is_active: Mapped[bool] = mapped_column(default=True)

    tenant: Mapped[Tenant] = relationship(back_populates="users")


class Job(Base, TimestampMixin):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_by: Mapped[Optional[str]] = mapped_column(String(32))

    candidates: Mapped[list["Candidate"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class Candidate(Base, TimestampMixin):
    __tablename__ = "candidates"
    __table_args__ = (Index("ix_candidates_tenant_job", "tenant_id", "job_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), default="")
    email: Mapped[Optional[str]] = mapped_column(String(255))
    resume_url: Mapped[Optional[str]] = mapped_column(String(500))
    resume_text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="new")

    job: Mapped[Job] = relationship(back_populates="candidates")
    screening: Mapped[Optional["Screening"]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", uselist=False
    )


class Screening(Base, TimestampMixin):
    """Agent output for one candidate against one job."""

    __tablename__ = "screenings"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id"), nullable=False)
    score: Mapped[int] = mapped_column(Integer, default=0)
    strengths: Mapped[list] = mapped_column(JSON, default=list)
    gaps: Mapped[list] = mapped_column(JSON, default=list)
    reasoning: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(80), default="")

    candidate: Mapped[Candidate] = relationship(back_populates="screening")


class OutreachDraft(Base, TimestampMixin):
    """A drafted message awaiting human approval. Never auto-sent."""

    __tablename__ = "outreach_drafts"

    STATUSES = ("pending", "approved", "rejected", "sent")

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id"), nullable=False)
    subject: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    decided_by: Mapped[Optional[str]] = mapped_column(String(32))
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class InterviewSession(Base, TimestampMixin):
    """An AI-conducted telephonic screening round.

    Consent is a hard gate: no call may be placed without a recorded consent
    timestamp, and the disclosure is spoken again at the start of the call.
    """

    __tablename__ = "interview_sessions"

    STATUSES = (
        "awaiting_consent",
        "scheduled",
        "in_progress",
        "completed",
        "no_answer",
        "declined",
        "failed",
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id"), nullable=False)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), nullable=False)

    status: Mapped[str] = mapped_column(String(30), default="awaiting_consent", index=True)
    phone_number: Mapped[Optional[str]] = mapped_column(String(32))
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Consent tracking - legally required before any call or recording.
    consent_given: Mapped[bool] = mapped_column(default=False)
    consent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    consent_method: Mapped[Optional[str]] = mapped_column(String(40))  # email_link, sms, verbal

    # Populated by the telephony provider
    provider_call_id: Mapped[Optional[str]] = mapped_column(String(120))
    recording_url: Mapped[Optional[str]] = mapped_column(String(500))
    transcript: Mapped[str] = mapped_column(Text, default="")
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0)

    questions: Mapped[list] = mapped_column(JSON, default=list)
    failure_reason: Mapped[Optional[str]] = mapped_column(Text)

    # Unguessable token that authorises the candidate-facing browser interview.
    # Anyone with this token can view/answer THIS session only — treat it as a
    # capability URL. Populated at create() time.
    candidate_token: Mapped[Optional[str]] = mapped_column(String(64), unique=True, index=True)


class InterviewReport(Base, TimestampMixin):
    """Structured evaluation of a completed interview.

    This is a RECOMMENDATION, never a decision. A human must action it.
    """

    __tablename__ = "interview_reports"

    RECOMMENDATIONS = ("advance", "hold", "reject")
    DECISIONS = ("pending", "advanced", "held", "rejected")

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("interview_sessions.id"), nullable=False)
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id"), nullable=False)

    overall_score: Mapped[int] = mapped_column(Integer, default=0)
    competencies: Mapped[list] = mapped_column(JSON, default=list)  # [{name, score, evidence}]
    strengths: Mapped[list] = mapped_column(JSON, default=list)
    concerns: Mapped[list] = mapped_column(JSON, default=list)
    recommendation: Mapped[str] = mapped_column(String(20), default="hold")
    reasoning: Mapped[str] = mapped_column(Text, default="")
    suggested_next_step: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(80), default="")

    # The human decision. Nothing progresses until this is set.
    human_decision: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    decided_by: Mapped[Optional[str]] = mapped_column(String(32))
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str] = mapped_column(Text, default="")


class InterviewNote(Base, TimestampMixin):
    """A recruiter-authored note attached to a live or completed interview session."""

    __tablename__ = "interview_notes"
    __table_args__ = (Index("ix_interview_notes_session", "session_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("interview_sessions.id"), nullable=False)
    author_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False)
    author_name: Mapped[str] = mapped_column(String(200), default="")
    body: Mapped[str] = mapped_column(Text, default="")


class Task(Base, TimestampMixin):
    """Async unit of agent work. The API enqueues; the worker consumes."""

    __tablename__ = "tasks"

    STATUSES = ("queued", "running", "done", "failed")

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    result: Mapped[Optional[dict]] = mapped_column(JSON)
    error: Mapped[Optional[str]] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class AuditLog(Base, TimestampMixin):
    """Immutable trail. Written on every agent action and human decision."""

    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(64), default="system")
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), default="")
    entity_id: Mapped[Optional[str]] = mapped_column(String(32))
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


__all__ = [
    "Base",
    "Tenant",
    "User",
    "Job",
    "Candidate",
    "Screening",
    "OutreachDraft",
    "InterviewSession",
    "InterviewReport",
    "InterviewNote",
    "Task",
    "AuditLog",
]
