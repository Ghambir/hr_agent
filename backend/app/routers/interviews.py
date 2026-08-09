from __future__ import annotations

import hmac
import logging
import secrets
from datetime import datetime, timezone
from urllib.parse import urlencode
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.interview import evaluate_interview, generate_questions
from app.agent.llm import get_llm
from app.agent.pipeline import AgentError
from app.core.config import get_settings
from app.core.db import get_db
from app.deps import Principal, get_owned_or_404, get_principal, require_role, scoped
from app.models import (
    Candidate,
    InterviewNote,
    InterviewReport,
    InterviewSession,
    Job,
    Tenant,
    User,
)
from app.schemas import (
    ConsentRequest,
    InterviewDecision,
    InterviewNoteCreate,
    InterviewNoteOut,
    InterviewReportOut,
    InterviewSessionOut,
    ScheduleInterviewRequest,
    TranscriptCallback,
)
from app.services import audit
from app.services.live_broadcast import broadcaster
from app.services.telephony import TelephonyError, build_prompts, get_telephony

logger = logging.getLogger("hireagent.interviews")

router = APIRouter(tags=["interviews"])


@router.post(
    "/candidates/{candidate_id}/interview",
    response_model=InterviewSessionOut,
    status_code=status.HTTP_201_CREATED,
)
def create_interview(
    candidate_id: str,
    payload: ScheduleInterviewRequest,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> InterviewSession:
    """Prepare an AI telephonic round.

    Creates the session and generates tailored questions, but does NOT dial.
    The session starts in 'awaiting_consent' and cannot be called until the
    candidate has explicitly consented.
    """
    candidate = get_owned_or_404(db, Candidate, candidate_id, principal)
    job = get_owned_or_404(db, Job, candidate.job_id, principal)

    llm = get_llm()
    try:
        question_set = generate_questions(
            llm,
            job_title=job.title,
            job_description=job.description,
            resume_text=candidate.resume_text,
        )
    except AgentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    session = InterviewSession(
        tenant_id=principal.tenant_id,
        candidate_id=candidate.id,
        job_id=job.id,
        phone_number=payload.phone_number,
        scheduled_at=payload.scheduled_at,
        status="awaiting_consent",
        questions=[q.model_dump() for q in question_set.questions],
        # Capability URL: /interview/<token>. Long enough to be unguessable.
        candidate_token=secrets.token_urlsafe(32),
    )
    db.add(session)
    db.flush()

    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor=principal.user_id,
        action="interview.created",
        entity_type="interview_session",
        entity_id=session.id,
        meta={"question_count": len(session.questions)},
    )
    db.commit()
    db.refresh(session)
    return session


@router.post("/interviews/{session_id}/consent", response_model=InterviewSessionOut)
def record_consent(
    session_id: str,
    payload: ConsentRequest,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> InterviewSession:
    """Record the candidate's consent decision.

    Consent is a hard gate. Without it the call cannot be placed, and a refusal
    is final for this session - it cannot be flipped back to consented.
    """
    session = get_owned_or_404(db, InterviewSession, session_id, principal)

    if session.status not in ("awaiting_consent",):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Session is '{session.status}', consent can no longer be recorded",
        )

    if not payload.consent_given:
        session.status = "declined"
        session.consent_given = False
        audit.record(
            db,
            tenant_id=principal.tenant_id,
            actor=principal.user_id,
            action="interview.consent_declined",
            entity_type="interview_session",
            entity_id=session.id,
        )
        db.commit()
        db.refresh(session)
        return session

    session.consent_given = True
    session.consent_at = datetime.now(timezone.utc)
    session.consent_method = payload.method
    session.status = "scheduled"

    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor=principal.user_id,
        action="interview.consent_given",
        entity_type="interview_session",
        entity_id=session.id,
        meta={"method": payload.method},
    )
    db.commit()
    db.refresh(session)
    return session


@router.post("/interviews/{session_id}/call", response_model=InterviewSessionOut)
def place_call(
    session_id: str,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> InterviewSession:
    """Dial the candidate. Refuses without recorded consent."""
    session = get_owned_or_404(db, InterviewSession, session_id, principal)

    if not session.consent_given:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot place call: candidate consent has not been recorded",
        )
    if session.status not in ("scheduled", "no_answer", "failed"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Session is '{session.status}', not ready to dial",
        )
    if not session.phone_number:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="No phone number on session"
        )

    tenant = db.get(Tenant, principal.tenant_id)
    job = db.get(Job, session.job_id)
    prompts = build_prompts(
        company=tenant.name if tenant else "the company",
        role=job.title if job else "this role",
        questions=session.questions,
    )

    try:
        result = get_telephony().place_call(
            to_number=session.phone_number, session_id=session.id, prompts=prompts
        )
    except TelephonyError as exc:
        # Provider refused the call (bad number, throttled, misconfig). Do NOT
        # advance the session — it stays 'scheduled' so the recruiter can retry
        # after fixing the cause.
        audit.record(
            db,
            tenant_id=principal.tenant_id,
            actor=principal.user_id,
            action="interview.call_failed",
            entity_type="interview_session",
            entity_id=session.id,
            meta={"reason": str(exc)},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Telephony provider refused the call: {exc}",
        ) from exc

    session.provider_call_id = result.provider_call_id
    session.status = "in_progress"

    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor=principal.user_id,
        action="interview.call_placed",
        entity_type="interview_session",
        entity_id=session.id,
        meta={"provider_call_id": result.provider_call_id},
    )
    db.commit()
    db.refresh(session)
    return session


@router.post(
    "/interviews/{session_id}/transcript",
    response_model=InterviewReportOut,
    status_code=status.HTTP_201_CREATED,
)
def submit_transcript(
    session_id: str,
    payload: TranscriptCallback,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> InterviewReport:
    """Attach the transcript and run the evaluation agent.

    In production the telephony provider calls this via a signed webhook once
    the recording is transcribed.
    """
    session = get_owned_or_404(db, InterviewSession, session_id, principal)

    if not session.consent_given:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Refusing to process a recording without recorded consent",
        )

    session.transcript = payload.transcript
    session.recording_url = payload.recording_url
    session.duration_seconds = payload.duration_seconds
    session.status = "completed"

    job = db.get(Job, session.job_id)
    llm = get_llm()
    try:
        evaluation = evaluate_interview(
            llm,
            job_title=job.title if job else "",
            job_description=job.description if job else "",
            transcript=payload.transcript,
        )
    except AgentError as exc:
        # Evaluation failing is not a dead end - the recruiter reviews manually.
        session.failure_reason = str(exc)
        audit.record(
            db,
            tenant_id=principal.tenant_id,
            actor="agent",
            action="interview.evaluation_failed",
            entity_type="interview_session",
            entity_id=session.id,
            meta={"reason": str(exc)},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    report = InterviewReport(
        tenant_id=principal.tenant_id,
        session_id=session.id,
        candidate_id=session.candidate_id,
        overall_score=evaluation.overall_score,
        competencies=[c.model_dump() for c in evaluation.competencies],
        strengths=evaluation.strengths,
        concerns=evaluation.concerns,
        recommendation=evaluation.recommendation,
        reasoning=evaluation.reasoning,
        suggested_next_step=evaluation.suggested_next_step,
        model=getattr(llm, "model_name", "unknown"),
        human_decision="pending",
    )
    db.add(report)
    db.flush()

    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor="agent",
        action="interview.evaluated",
        entity_type="interview_report",
        entity_id=report.id,
        meta={
            "recommendation": evaluation.recommendation,
            "score": evaluation.overall_score,
        },
    )
    db.commit()
    db.refresh(report)
    return report


@router.get("/interviews/pending-review", response_model=list[InterviewReportOut])
def pending_review(
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
) -> list[InterviewReport]:
    """Interview reports awaiting a human decision."""
    stmt = (
        scoped(select(InterviewReport), InterviewReport, principal)
        .where(InterviewReport.human_decision == "pending")
        .order_by(InterviewReport.created_at.asc())
    )
    return list(db.scalars(stmt).all())


@router.post("/interviews/reports/{report_id}/decide", response_model=InterviewReportOut)
def decide(
    report_id: str,
    payload: InterviewDecision,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> InterviewReport:
    """Record the human decision. The AI recommendation is advisory only."""
    report = get_owned_or_404(db, InterviewReport, report_id, principal)

    if report.human_decision != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Report already decided: {report.human_decision}",
        )

    report.human_decision = payload.decision
    report.decision_note = payload.note
    report.decided_by = principal.user_id
    report.decided_at = datetime.now(timezone.utc)

    candidate = db.get(Candidate, report.candidate_id)
    if candidate is not None:
        candidate.status = {
            "advanced": "advanced",
            "rejected": "rejected",
            "held": "on_hold",
        }[payload.decision]

    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor=principal.user_id,
        action=f"interview.{payload.decision}",
        entity_type="interview_report",
        entity_id=report.id,
        meta={
            "ai_recommendation": report.recommendation,
            "human_decision": payload.decision,
            "agreed_with_ai": report.recommendation
            == {"advanced": "advance", "rejected": "reject", "held": "hold"}[
                payload.decision
            ],
        },
    )
    db.commit()
    db.refresh(report)
    return report


@router.get("/interviews/{session_id}", response_model=InterviewSessionOut)
def get_session(
    session_id: str,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> InterviewSession:
    return get_owned_or_404(db, InterviewSession, session_id, principal)


@router.get(
    "/interviews/{session_id}/notes",
    response_model=list[InterviewNoteOut],
)
def list_notes(
    session_id: str,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> list[InterviewNote]:
    get_owned_or_404(db, InterviewSession, session_id, principal)
    stmt = (
        select(InterviewNote)
        .where(InterviewNote.session_id == session_id)
        .where(InterviewNote.tenant_id == principal.tenant_id)
        .order_by(InterviewNote.created_at.asc())
    )
    return list(db.scalars(stmt).all())


@router.post(
    "/interviews/{session_id}/notes",
    response_model=InterviewNoteOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_note(
    session_id: str,
    payload: InterviewNoteCreate,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> InterviewNote:
    """Append one HR note to the session. Broadcasts live so co-watchers see it."""
    get_owned_or_404(db, InterviewSession, session_id, principal)
    user = db.get(User, principal.user_id)
    note = InterviewNote(
        tenant_id=principal.tenant_id,
        session_id=session_id,
        author_id=principal.user_id,
        author_name=(user.full_name or user.email) if user else "recruiter",
        body=payload.body.strip(),
    )
    db.add(note)
    db.flush()
    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor=principal.user_id,
        action="interview.note_added",
        entity_type="interview_session",
        entity_id=session_id,
        meta={"note_id": note.id},
    )
    db.commit()
    db.refresh(note)
    await broadcaster.publish(
        session_id,
        {
            "type": "note",
            "note_id": note.id,
            "author_name": note.author_name,
            "body": note.body,
            "at": note.created_at.isoformat(),
        },
    )
    return note


def _evaluate_and_report(db: Session, session: InterviewSession) -> None:
    """Run the AI evaluation on a completed session and persist a report.

    Shared by every "we now have a transcript" path: Exotel webhook, Twilio's
    per-question transcripts once all have arrived, or any future provider.
    Silent on failure — the recruiter can still act on the transcript by hand.
    """
    job = db.get(Job, session.job_id)
    llm = get_llm()
    try:
        evaluation = evaluate_interview(
            llm,
            job_title=job.title if job else "",
            job_description=job.description if job else "",
            transcript=session.transcript,
        )
    except AgentError as exc:
        session.failure_reason = str(exc)
        audit.record(
            db,
            tenant_id=session.tenant_id,
            actor="agent",
            action="interview.evaluation_failed",
            entity_type="interview_session",
            entity_id=session.id,
            meta={"reason": str(exc)},
        )
        return

    report = InterviewReport(
        tenant_id=session.tenant_id,
        session_id=session.id,
        candidate_id=session.candidate_id,
        overall_score=evaluation.overall_score,
        competencies=[c.model_dump() for c in evaluation.competencies],
        strengths=evaluation.strengths,
        concerns=evaluation.concerns,
        recommendation=evaluation.recommendation,
        reasoning=evaluation.reasoning,
        suggested_next_step=evaluation.suggested_next_step,
        model=getattr(llm, "model_name", "unknown"),
        human_decision="pending",
    )
    db.add(report)
    db.flush()
    audit.record(
        db,
        tenant_id=session.tenant_id,
        actor="agent",
        action="interview.evaluated",
        entity_type="interview_report",
        entity_id=report.id,
        meta={
            "recommendation": evaluation.recommendation,
            "score": evaluation.overall_score,
            "source": "webhook",
        },
    )


# ---------- Exotel webhooks ----------
# These endpoints are UNAUTHENTICATED (Exotel can't send our JWT). Trust is
# established two ways:
#   1. Every callback URL we register carries ?secret=<shared secret> which we
#      compare with hmac.compare_digest.
#   2. We only ever touch the session named in the callback's session_id — no
#      cross-session writes.

def _verify_exotel_secret(secret: str | None) -> None:
    expected = get_settings().exotel_webhook_secret
    if not expected:
        # No secret configured means we haven't onboarded Exotel yet; reject
        # rather than accept blindly.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Exotel webhook secret is not configured on the server",
        )
    if not secret or not hmac.compare_digest(secret, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Invalid webhook secret"
        )


@router.get("/interviews/webhooks/exotel/passthru")
def exotel_passthru(
    session_id: str = Query(...),
    secret: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """Serves the interview script to Exotel at call time.

    Wire this URL into a Passthru applet inside your ExoML flow so the flow can
    fetch per-candidate prompts. Response is a plain JSON list of strings; the
    disclosure is prompts[0].
    """
    _verify_exotel_secret(secret)
    session = db.get(InterviewSession, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if not session.consent_given:
        # We should never be dialling in this state, but if we somehow are,
        # tell Exotel to bail rather than proceed.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No consent on file for this session",
        )

    tenant = db.get(Tenant, session.tenant_id)
    job = db.get(Job, session.job_id)
    prompts = build_prompts(
        company=tenant.name if tenant else "the company",
        role=job.title if job else "this role",
        questions=session.questions,
    )
    return {"session_id": session.id, "prompts": prompts}


@router.post("/interviews/webhooks/exotel/status")
async def exotel_status_callback(
    request: Request,
    session_id: str = Query(...),
    secret: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> Response:
    """Terminal call events from Exotel: completed, no-answer, busy, failed.

    Payload varies by Exotel account config — we tolerate either form-encoded
    or JSON and pick out the fields we need.
    """
    _verify_exotel_secret(secret)

    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        payload: dict = await request.json()
    else:
        form = await request.form()
        payload = {k: v for k, v in form.items()}

    session = db.get(InterviewSession, session_id)
    if session is None:
        # Log-only; don't 404, Exotel would keep retrying and we've lost the row.
        logger.warning("exotel status callback for unknown session %s", session_id)
        return Response(status_code=204)

    call_status = str(payload.get("CallStatus") or payload.get("Status") or "").lower()
    recording_url = payload.get("RecordingUrl") or payload.get("recording_url")
    duration = payload.get("ConversationDuration") or payload.get("DialCallDuration") or 0
    try:
        duration_int = int(duration)
    except (TypeError, ValueError):
        duration_int = 0

    # Map Exotel's call statuses onto our session states.
    mapping = {
        "completed": "completed",
        "in-progress": "in_progress",
        "no-answer": "no_answer",
        "busy": "no_answer",
        "failed": "failed",
        "canceled": "failed",
    }
    new_status = mapping.get(call_status)
    if new_status is not None:
        session.status = new_status
    if recording_url:
        session.recording_url = str(recording_url)
    if duration_int:
        session.duration_seconds = duration_int

    audit.record(
        db,
        tenant_id=session.tenant_id,
        actor="telephony",
        action="interview.status_callback",
        entity_type="interview_session",
        entity_id=session.id,
        meta={
            "call_status": call_status,
            "recording_url": bool(recording_url),
            "duration_seconds": duration_int,
        },
    )
    db.commit()
    return Response(status_code=204)


@router.post("/interviews/webhooks/exotel/transcript")
async def exotel_transcript_callback(
    request: Request,
    session_id: str = Query(...),
    secret: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> Response:
    """Delivers the transcribed call and runs evaluation.

    Point this URL at whatever produces your transcript — Exotel's Voicebot,
    a Whisper worker, or an external STT pipeline that writes back over HTTP.
    """
    _verify_exotel_secret(secret)

    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        payload: dict = await request.json()
    else:
        form = await request.form()
        payload = {k: v for k, v in form.items()}

    transcript = str(payload.get("transcript") or payload.get("Transcript") or "")
    if not transcript.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="No transcript in payload"
        )

    session = db.get(InterviewSession, session_id)
    if session is None:
        logger.warning("exotel transcript callback for unknown session %s", session_id)
        return Response(status_code=204)

    if not session.consent_given:
        # Consistent with submit_transcript: never evaluate a recording that
        # legally should not exist.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Refusing to evaluate a transcript without recorded consent",
        )

    session.transcript = transcript
    if payload.get("RecordingUrl") and not session.recording_url:
        session.recording_url = str(payload["RecordingUrl"])
    if payload.get("duration_seconds"):
        try:
            session.duration_seconds = int(payload["duration_seconds"])
        except (TypeError, ValueError):
            pass
    session.status = "completed"

    job = db.get(Job, session.job_id)
    llm = get_llm()
    try:
        evaluation = evaluate_interview(
            llm,
            job_title=job.title if job else "",
            job_description=job.description if job else "",
            transcript=transcript,
        )
    except AgentError as exc:
        session.failure_reason = str(exc)
        audit.record(
            db,
            tenant_id=session.tenant_id,
            actor="agent",
            action="interview.evaluation_failed",
            entity_type="interview_session",
            entity_id=session.id,
            meta={"reason": str(exc)},
        )
        db.commit()
        return Response(status_code=204)

    report = InterviewReport(
        tenant_id=session.tenant_id,
        session_id=session.id,
        candidate_id=session.candidate_id,
        overall_score=evaluation.overall_score,
        competencies=[c.model_dump() for c in evaluation.competencies],
        strengths=evaluation.strengths,
        concerns=evaluation.concerns,
        recommendation=evaluation.recommendation,
        reasoning=evaluation.reasoning,
        suggested_next_step=evaluation.suggested_next_step,
        model=getattr(llm, "model_name", "unknown"),
        human_decision="pending",
    )
    db.add(report)
    db.flush()
    audit.record(
        db,
        tenant_id=session.tenant_id,
        actor="agent",
        action="interview.evaluated",
        entity_type="interview_report",
        entity_id=report.id,
        meta={
            "recommendation": evaluation.recommendation,
            "score": evaluation.overall_score,
            "source": "webhook",
        },
    )
    db.commit()
    return Response(status_code=204)


# ---------- Twilio webhooks ----------
# Twilio flow: place_call points Twilio at /voice, which returns TwiML for the
# current question index. Each <Record> transcribes to /transcript?q=<i>, and
# on the last question we assemble the transcript and run evaluation.

def _verify_twilio_secret(secret: str | None) -> None:
    expected = get_settings().twilio_webhook_secret
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Twilio webhook secret is not configured on the server",
        )
    if not secret or not hmac.compare_digest(secret, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Invalid webhook secret"
        )


def _twilio_url(path: str, session_id: str, secret: str, **extra: str) -> str:
    params = {"session_id": session_id, "secret": secret, **extra}
    return f"{path}?{urlencode(params)}"


@router.api_route("/interviews/webhooks/twilio/voice", methods=["GET", "POST"])
async def twilio_voice(
    session_id: str = Query(...),
    q: int = Query(default=0),
    secret: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> Response:
    """Serves the TwiML for the next step of the call.

    Called by Twilio on connect (q=0, plays disclosure) and then again after
    each <Record>'s `action` fires (q=1, q=2, ...) to serve the next question.
    """
    _verify_twilio_secret(secret)
    session = db.get(InterviewSession, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if not session.consent_given:
        # Should never happen — place_call refuses without consent — but if it
        # somehow does, hang up rather than record.
        return Response(
            content='<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>',
            media_type="application/xml",
        )

    voice = get_settings().twilio_voice
    tenant = db.get(Tenant, session.tenant_id)
    job = db.get(Job, session.job_id)
    questions = session.questions or []
    company = tenant.name if tenant else "the company"
    role = job.title if job else "this role"

    def say(text: str) -> str:
        return f'<Say voice="{xml_escape(voice)}">{xml_escape(text)}</Say>'

    def record(next_q: int) -> str:
        action = _twilio_url(
            "/interviews/webhooks/twilio/voice", session_id, secret or "", q=str(next_q),
        )
        transcribe_cb = _twilio_url(
            "/interviews/webhooks/twilio/transcript", session_id, secret or "", q=str(next_q - 1),
        )
        return (
            f'<Record maxLength="90" timeout="4" playBeep="true" '
            f'trim="trim-silence" transcribe="true" '
            f'transcribeCallback="{xml_escape(transcribe_cb)}" '
            f'action="{xml_escape(action)}" method="GET"/>'
        )

    parts: list[str] = ['<?xml version="1.0" encoding="UTF-8"?>', "<Response>"]

    if q == 0:
        # Disclosure + first question.
        parts.append(say(CONSENT_DISCLOSURE.format(company=company, role=role)))
        parts.append('<Pause length="1"/>')
        if questions:
            parts.append(say(questions[0]["text"]))
            parts.append(record(next_q=1))
        else:
            parts.append(say("We have no questions prepared. Goodbye."))
            parts.append("<Hangup/>")
    elif q < len(questions):
        parts.append(say(questions[q]["text"]))
        parts.append(record(next_q=q + 1))
    else:
        parts.append(say(
            "That is all my questions. Thank you for your time. "
            "A recruiter will review this conversation and be in touch."
        ))
        parts.append("<Hangup/>")

    parts.append("</Response>")
    return Response(content="".join(parts), media_type="application/xml")


@router.post("/interviews/webhooks/twilio/status")
async def twilio_status_callback(
    request: Request,
    session_id: str = Query(...),
    secret: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> Response:
    """Terminal call events from Twilio."""
    _verify_twilio_secret(secret)
    form = await request.form()
    payload = {k: v for k, v in form.items()}

    session = db.get(InterviewSession, session_id)
    if session is None:
        logger.warning("twilio status callback for unknown session %s", session_id)
        return Response(status_code=204)

    call_status = str(payload.get("CallStatus", "")).lower()
    duration = payload.get("CallDuration") or 0
    try:
        duration_int = int(duration)
    except (TypeError, ValueError):
        duration_int = 0

    mapping = {
        "completed": "completed",
        "in-progress": "in_progress",
        "no-answer": "no_answer",
        "busy": "no_answer",
        "failed": "failed",
        "canceled": "failed",
    }
    new_status = mapping.get(call_status)
    if new_status is not None:
        # Don't downgrade 'completed' back to something else if callbacks arrive
        # out of order.
        if not (session.status == "completed" and new_status != "completed"):
            session.status = new_status
    if duration_int:
        session.duration_seconds = duration_int

    audit.record(
        db,
        tenant_id=session.tenant_id,
        actor="telephony",
        action="interview.status_callback",
        entity_type="interview_session",
        entity_id=session.id,
        meta={"call_status": call_status, "duration_seconds": duration_int, "provider": "twilio"},
    )
    db.commit()
    return Response(status_code=204)


@router.post("/interviews/webhooks/twilio/transcript")
async def twilio_transcript_callback(
    request: Request,
    session_id: str = Query(...),
    q: int = Query(default=0),
    secret: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> Response:
    """One per-question transcript from Twilio.

    Twilio's built-in transcription is English-only and rough. For serious use,
    swap this for a Whisper-based worker later — the shape stays the same.
    """
    _verify_twilio_secret(secret)
    form = await request.form()
    payload = {k: v for k, v in form.items()}

    transcription_text = str(payload.get("TranscriptionText") or "").strip()
    recording_url = payload.get("RecordingUrl")

    session = db.get(InterviewSession, session_id)
    if session is None:
        logger.warning("twilio transcript callback for unknown session %s", session_id)
        return Response(status_code=204)
    if not session.consent_given:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Refusing to record a transcript without recorded consent",
        )

    questions = session.questions or []
    q_text = questions[q]["text"] if 0 <= q < len(questions) else f"Question {q + 1}"
    segment = f"Interviewer: {q_text}\nCandidate: {transcription_text or '(no speech detected)'}\n"

    # Append rather than overwrite so partial transcripts survive callback retries.
    existing = session.transcript or ""
    if segment not in existing:
        session.transcript = existing + segment

    if recording_url and not session.recording_url:
        session.recording_url = str(recording_url)

    # When the last question's transcript arrives, run the evaluation.
    is_last = q >= len(questions) - 1
    if is_last:
        session.status = "completed"
        _evaluate_and_report(db, session)

    db.commit()
    return Response(status_code=204)
