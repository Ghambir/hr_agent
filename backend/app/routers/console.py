from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.llm import get_llm
from app.core.config import get_settings
from app.core.db import get_db
from app.deps import Principal, get_principal, scoped
from app.models import Candidate, InterviewReport, InterviewSession, Job, Screening
from app.services.telephony import get_telephony

router = APIRouter(prefix="/console", tags=["console"])

INTENT_SYSTEM = """You translate a recruiter's plain-English request into one command.

Return ONLY valid JSON, no prose, no fences:
{"intent": "<one of the listed intents>",
 "args": {<string keys and values>},
 "restated": "<one sentence restating what you understood>"}

Available intents:
- list_jobs                  args: {}
- list_candidates            args: {"job": "<job title or partial>"}
- rank_candidates            args: {"job": "<job title or partial>"}
- pending_approvals          args: {}
- pending_interviews         args: {}
- schedule_interview         args: {"candidate": "<name>", "phone": "<number if given>"}
- call_candidate             args: {"candidate": "<name>"}
- unknown                    args: {}

Use "unknown" if the request does not clearly map to one intent.
Never invent a candidate name or phone number that was not given."""

# Intents that contact a real person or change someone's status. These are never
# executed straight from a prompt - the UI must show a confirmation first.
REQUIRES_CONFIRMATION = {"schedule_interview", "call_candidate"}


class CommandRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class Intent(BaseModel):
    intent: str
    args: dict[str, str] = Field(default_factory=dict)
    restated: str = ""


class CommandResponse(BaseModel):
    intent: str
    restated: str
    needs_confirmation: bool
    message: str
    data: list[dict[str, Any]] = Field(default_factory=list)


def _find_job(db: Session, principal: Principal, hint: str) -> Job | None:
    stmt = scoped(select(Job), Job, principal)
    jobs = list(db.scalars(stmt).all())
    if not jobs:
        return None
    if not hint:
        return jobs[0]
    lowered = hint.lower()
    for job in jobs:
        if lowered in job.title.lower():
            return job
    return None


def _find_candidate(db: Session, principal: Principal, hint: str) -> Candidate | None:
    if not hint:
        return None
    stmt = scoped(select(Candidate), Candidate, principal)
    lowered = hint.lower()
    for candidate in db.scalars(stmt).all():
        if lowered in candidate.name.lower():
            return candidate
    return None


@router.post("/command", response_model=CommandResponse)
def run_command(
    payload: CommandRequest,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> CommandResponse:
    """Interpret a plain-English request and either answer it or propose an action.

    Read-only intents run immediately. Anything that would contact a candidate
    returns needs_confirmation=True and performs no action - the recruiter
    confirms through the normal endpoints.
    """
    llm = get_llm()
    try:
        intent = Intent.model_validate(
            llm.complete_json(system=INTENT_SYSTEM, user=payload.text)
        )
    except (ValidationError, ValueError, KeyError):
        return CommandResponse(
            intent="unknown",
            restated="",
            needs_confirmation=False,
            message="I couldn't read that as a command. Try 'show pending approvals' "
            "or 'rank candidates for Production Supervisor'.",
        )

    name = intent.intent
    args = intent.args

    if name == "list_jobs":
        jobs = list(db.scalars(scoped(select(Job), Job, principal)).all())
        return CommandResponse(
            intent=name,
            restated=intent.restated,
            needs_confirmation=False,
            message=f"{len(jobs)} open role(s)." if jobs else "No roles yet.",
            data=[{"id": j.id, "title": j.title, "status": j.status} for j in jobs],
        )

    if name in ("list_candidates", "rank_candidates"):
        job = _find_job(db, principal, args.get("job", ""))
        if job is None:
            return CommandResponse(
                intent=name, restated=intent.restated, needs_confirmation=False,
                message="I couldn't find that role. Check the title and try again.",
            )
        rows = db.execute(
            select(Candidate, Screening)
            .join(Screening, Screening.candidate_id == Candidate.id)
            .where(
                Candidate.tenant_id == principal.tenant_id,
                Candidate.job_id == job.id,
            )
            .order_by(Screening.score.desc())
        ).all()
        return CommandResponse(
            intent=name,
            restated=intent.restated,
            needs_confirmation=False,
            message=f"{len(rows)} screened candidate(s) for {job.title}.",
            data=[
                {
                    "id": c.id,
                    "name": c.name,
                    "score": s.score,
                    "status": c.status,
                    "reasoning": s.reasoning,
                }
                for c, s in rows
            ],
        )

    if name == "pending_approvals":
        from app.models import OutreachDraft

        drafts = list(
            db.scalars(
                scoped(select(OutreachDraft), OutreachDraft, principal).where(
                    OutreachDraft.status == "pending"
                )
            ).all()
        )
        return CommandResponse(
            intent=name, restated=intent.restated, needs_confirmation=False,
            message=f"{len(drafts)} draft(s) waiting on you.",
            data=[{"id": d.id, "subject": d.subject} for d in drafts],
        )

    if name == "pending_interviews":
        reports = list(
            db.scalars(
                scoped(select(InterviewReport), InterviewReport, principal).where(
                    InterviewReport.human_decision == "pending"
                )
            ).all()
        )
        return CommandResponse(
            intent=name, restated=intent.restated, needs_confirmation=False,
            message=f"{len(reports)} interview report(s) waiting on your decision.",
            data=[
                {
                    "id": r.id,
                    "candidate_id": r.candidate_id,
                    "score": r.overall_score,
                    "recommendation": r.recommendation,
                }
                for r in reports
            ],
        )

    if name in REQUIRES_CONFIRMATION:
        candidate = _find_candidate(db, principal, args.get("candidate", ""))
        if candidate is None:
            return CommandResponse(
                intent=name, restated=intent.restated, needs_confirmation=False,
                message="I couldn't match that candidate by name. "
                "Open the role and pick them from the list instead.",
            )
        return CommandResponse(
            intent=name,
            restated=intent.restated,
            needs_confirmation=True,
            message=(
                f"This would contact {candidate.name} directly. "
                "Confirm below to continue — nothing has been sent or dialled."
            ),
            data=[
                {
                    "id": candidate.id,
                    "name": candidate.name,
                    "phone": args.get("phone", ""),
                    "action": name,
                }
            ],
        )

    return CommandResponse(
        intent="unknown",
        restated=intent.restated,
        needs_confirmation=False,
        message="I can list roles, rank candidates, show what's waiting on you, "
        "or set up an interview. Try 'what's waiting on me?'",
    )


@router.get("/telephony", response_model=dict)
def telephony_status(
    _: Principal = Depends(get_principal),
) -> dict:
    """Tells the UI which provider is wired up and whether public URLs are configured.

    The Calls page uses this to warn the recruiter when things are misconfigured
    — e.g. handing candidates a localhost link that they can't open.
    """
    provider = get_telephony()
    settings = get_settings()
    return {
        "provider": getattr(provider, "name", "unknown"),
        "public_app_url": settings.public_app_url or "",
    }


@router.get("/activity", response_model=list[dict])
def activity(
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
) -> list[dict]:
    """Recent and in-flight interview calls, newest first."""
    sessions = list(
        db.scalars(
            scoped(select(InterviewSession), InterviewSession, principal).order_by(
                InterviewSession.created_at.desc()
            )
        ).all()
    )
    # Server-generated so the recruiter can't accidentally hand out a localhost
    # URL. If PUBLIC_APP_URL isn't set, we send None and the UI falls back to
    # its own origin (fine for local demos).
    app_base = get_settings().public_app_url.rstrip("/") if get_settings().public_app_url else ""

    out = []
    for session in sessions:
        candidate = db.get(Candidate, session.candidate_id)
        report = db.scalar(
            select(InterviewReport).where(InterviewReport.session_id == session.id)
        )
        out.append(
            {
                "session_id": session.id,
                "candidate_name": candidate.name if candidate else "Unknown",
                "candidate_id": session.candidate_id,
                "status": session.status,
                "consent_given": session.consent_given,
                "consent_method": session.consent_method,
                "consent_at": session.consent_at.isoformat() if session.consent_at else None,
                "duration_seconds": session.duration_seconds,
                "created_at": session.created_at.isoformat(),
                "transcript": session.transcript,
                "candidate_token": session.candidate_token,
                "candidate_url": (
                    f"{app_base}/interview/{session.candidate_token}"
                    if app_base and session.candidate_token else None
                ),
                "report": (
                    {
                        "id": report.id,
                        "score": report.overall_score,
                        "recommendation": report.recommendation,
                        "human_decision": report.human_decision,
                        "suggested_next_step": report.suggested_next_step,
                    }
                    if report
                    else None
                ),
            }
        )
    return out
