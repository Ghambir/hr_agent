from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- auth ----------
class SignupRequest(BaseModel):
    company_name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


class UserOut(ORMModel):
    id: str
    email: str
    full_name: str | None
    role: str
    tenant_id: str


# ---------- jobs ----------
class JobCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""


class JobOut(ORMModel):
    id: str
    title: str
    description: str
    status: str
    created_at: datetime


# ---------- candidates ----------
class CandidateCreate(BaseModel):
    name: str = Field(default="", max_length=200)
    email: EmailStr | None = None
    resume_text: str = Field(min_length=1)


class ScreeningOut(ORMModel):
    score: int
    strengths: list[str]
    gaps: list[str]
    reasoning: str
    model: str


class CandidateOut(ORMModel):
    id: str
    job_id: str
    name: str
    email: str | None
    status: str
    created_at: datetime
    screening: ScreeningOut | None = None


class RankedCandidate(BaseModel):
    candidate_id: str
    name: str
    score: int
    reasoning: str


# ---------- drafts / approvals ----------
class DraftOut(ORMModel):
    id: str
    candidate_id: str
    subject: str
    body: str
    status: str
    created_at: datetime


class ApprovalDecision(BaseModel):
    """Recruiters may edit the draft text as part of approving it."""

    subject: str | None = None
    body: str | None = None


# ---------- interviews ----------
class ScheduleInterviewRequest(BaseModel):
    phone_number: str = Field(min_length=6, max_length=32)
    scheduled_at: datetime | None = None


class ConsentRequest(BaseModel):
    """Consent must be affirmative and its capture method recorded."""

    consent_given: bool
    method: str = Field(default="email_link", pattern="^(email_link|sms|verbal|portal)$")


class TranscriptCallback(BaseModel):
    transcript: str
    recording_url: str | None = None
    duration_seconds: int = Field(default=0, ge=0)


class InterviewSessionOut(ORMModel):
    id: str
    candidate_id: str
    job_id: str
    status: str
    phone_number: str | None
    consent_given: bool
    consent_at: datetime | None
    questions: list
    duration_seconds: int
    created_at: datetime
    candidate_token: str | None = None


class CompetencyOut(BaseModel):
    name: str
    score: int
    evidence: str = ""


class InterviewReportOut(ORMModel):
    id: str
    session_id: str
    candidate_id: str
    overall_score: int
    competencies: list
    strengths: list
    concerns: list
    recommendation: str
    reasoning: str
    suggested_next_step: str
    human_decision: str
    decision_note: str
    created_at: datetime


class InterviewDecision(BaseModel):
    decision: str = Field(pattern="^(advanced|held|rejected)$")
    note: str = ""


class InterviewNoteCreate(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


class InterviewNoteOut(ORMModel):
    id: str
    session_id: str
    author_id: str
    author_name: str
    body: str
    created_at: datetime


# ---------- tasks ----------
class TaskOut(ORMModel):
    id: str
    type: str
    status: str
    result: dict | None
    error: str | None
