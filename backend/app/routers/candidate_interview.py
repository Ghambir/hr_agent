"""Public candidate-facing interview endpoints.

Auth model: unauthenticated, gated by an unguessable capability token on the
session (`candidate_token`). The token is generated at interview-create time
and delivered to the candidate as a link. Anyone with the link can complete
THAT session; there is no cross-session escalation possible from a token.

Routes:
- GET  /interview/{token}                    session info + questions (after consent)
- POST /interview/{token}/consent            candidate consents in-page
- POST /interview/{token}/segment            append a transcript segment (Q + answer)
- POST /interview/{token}/complete           end + trigger evaluation
- WS   /interview/{token}/live               push live transcript segments (candidate → us)
- WS   /interviews/{session_id}/watch        recruiter subscribes (authenticated via query token)
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import SessionLocal, get_db
from app.core.security import decode_token
from app.models import Candidate, InterviewSession, Job, Tenant, User
from app.services.live_broadcast import broadcaster
from app.services.telephony import CONSENT_DISCLOSURE

logger = logging.getLogger("hireagent.candidate_interview")

router = APIRouter(tags=["candidate-interview"])


def _get_by_token(db: Session, token: str) -> InterviewSession:
    session = db.query(InterviewSession).filter(
        InterviewSession.candidate_token == token
    ).one_or_none()
    if session is None:
        # Same shape for unknown/expired tokens so we don't leak existence.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interview link not found")
    return session


class CandidatePublicView(BaseModel):
    session_id: str
    status: str
    consent_given: bool
    company: str
    role: str
    disclosure: str
    questions: list[dict] = Field(default_factory=list)
    already_completed: bool


@router.get("/interview/{token}", response_model=CandidatePublicView)
def get_public_session(token: str, db: Session = Depends(get_db)) -> CandidatePublicView:
    session = _get_by_token(db, token)
    tenant = db.get(Tenant, session.tenant_id)
    job = db.get(Job, session.job_id)
    company = tenant.name if tenant else "the company"
    role = job.title if job else "this role"

    # Only reveal questions once consent has been recorded — before that the
    # candidate should only see the disclosure.
    questions = [
        {"index": i, "text": q.get("text", "")}
        for i, q in enumerate(session.questions or [])
    ] if session.consent_given else []

    return CandidatePublicView(
        session_id=session.id,
        status=session.status,
        consent_given=session.consent_given,
        company=company,
        role=role,
        disclosure=CONSENT_DISCLOSURE.format(company=company, role=role),
        questions=questions,
        already_completed=session.status in ("completed", "declined", "failed"),
    )


class ConsentBody(BaseModel):
    agree: bool


@router.post("/interview/{token}/consent", response_model=CandidatePublicView)
def public_consent(token: str, body: ConsentBody, db: Session = Depends(get_db)) -> CandidatePublicView:
    session = _get_by_token(db, token)
    if session.status not in ("awaiting_consent", "scheduled"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Session is '{session.status}', consent no longer accepted",
        )
    if not body.agree:
        session.status = "declined"
        session.consent_given = False
        db.commit()
        return get_public_session(token, db)

    session.consent_given = True
    session.consent_at = datetime.now(timezone.utc)
    session.consent_method = "portal"
    session.status = "in_progress"
    db.commit()
    db.refresh(session)
    return get_public_session(token, db)


class SegmentBody(BaseModel):
    question_index: int = Field(ge=0)
    question_text: str = Field(default="", max_length=2000)
    answer_text: str = Field(default="", max_length=20000)


@router.post("/interview/{token}/segment")
async def append_segment(
    token: str,
    body: SegmentBody = Body(...),
    db: Session = Depends(get_db),
) -> Response:
    """Append one Q/A pair to the transcript. Also broadcasts live.

    The candidate page calls this after each answer so the transcript persists
    even if the browser crashes before /complete.
    """
    session = _get_by_token(db, token)
    if not session.consent_given:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Consent required"
        )
    if session.status not in ("in_progress",):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Session is '{session.status}', not accepting answers",
        )

    q_text = body.question_text.strip() or f"Question {body.question_index + 1}"
    a_text = body.answer_text.strip() or "(no speech detected)"
    segment = f"Interviewer: {q_text}\nCandidate: {a_text}\n"

    existing = session.transcript or ""
    # Idempotent: browsers retry on flaky networks, we don't want dupes.
    if segment not in existing:
        session.transcript = existing + segment
        db.commit()

    await broadcaster.publish(
        session.id,
        {
            "type": "segment",
            "question_index": body.question_index,
            "question_text": q_text,
            "answer_text": a_text,
            "at": datetime.now(timezone.utc).isoformat(),
        },
    )
    return Response(status_code=204)


class CompleteBody(BaseModel):
    duration_seconds: int = Field(default=0, ge=0, le=60 * 60 * 4)


@router.post("/interview/{token}/complete")
async def complete_interview(
    token: str,
    body: CompleteBody = Body(default=CompleteBody()),
    db: Session = Depends(get_db),
) -> Response:
    """Mark session completed and kick off AI evaluation.

    Evaluation reuses the same helper the phone paths use, so behaviour and
    audit trail stay consistent.
    """
    session = _get_by_token(db, token)
    if not session.consent_given:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Consent required")

    if body.duration_seconds:
        session.duration_seconds = body.duration_seconds
    session.status = "completed"
    db.commit()

    from app.routers.interviews import _evaluate_and_report  # avoids import cycle

    db.refresh(session)
    _evaluate_and_report(db, session)
    db.commit()

    await broadcaster.publish(
        session.id, {"type": "complete", "at": datetime.now(timezone.utc).isoformat()}
    )
    return Response(status_code=204)


# ---------- WebSockets ----------

@router.websocket("/interview/{token}/live")
async def candidate_ws(websocket: WebSocket, token: str) -> None:
    """Candidate pushes lightweight live-transcript events as they speak.

    Message shape (JSON): {"type": "partial"|"final"|"question", ...}
    We only forward — persistence happens via POST /segment. That split keeps
    the DB write once-per-question rather than tens of times per second.
    """
    await websocket.accept()
    db = SessionLocal()
    try:
        session = db.query(InterviewSession).filter(
            InterviewSession.candidate_token == token
        ).one_or_none()
        if session is None:
            await websocket.close(code=4404)
            return
        session_id = session.id
        consent = session.consent_given
    finally:
        db.close()

    if not consent:
        await websocket.close(code=4403)
        return

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            event["at"] = datetime.now(timezone.utc).isoformat()
            await broadcaster.publish(session_id, event)
    except WebSocketDisconnect:
        return
    except Exception:  # noqa: BLE001
        logger.exception("candidate ws error for session %s", session_id)
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001
            pass


@router.websocket("/interviews/{session_id}/watch")
async def recruiter_watch_ws(
    websocket: WebSocket,
    session_id: str,
) -> None:
    """Recruiter subscribes to live transcript for one session.

    Auth: browser passes ?token=<jwt access token> as a query param because
    WebSocket clients can't set Authorization headers. We validate + tenant-
    scope the same way as REST endpoints.
    """
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4401)
        return
    claims = decode_token(token)
    if claims is None or claims.get("type") != "access":
        await websocket.close(code=4401)
        return

    db = SessionLocal()
    try:
        user = db.get(User, claims.get("sub"))
        if user is None or not user.is_active:
            await websocket.close(code=4401)
            return
        session = db.get(InterviewSession, session_id)
        if session is None or session.tenant_id != user.tenant_id:
            # Same-shape 404 — don't reveal cross-tenant existence.
            await websocket.close(code=4404)
            return
    finally:
        db.close()

    await websocket.accept()
    history, queue = await broadcaster.subscribe(session_id)
    try:
        for event in history:
            await websocket.send_json(event)
        while True:
            event = await queue.get()
            await websocket.send_json(event)
    except WebSocketDisconnect:
        return
    except Exception:  # noqa: BLE001
        logger.exception("watch ws error for session %s", session_id)
    finally:
        await broadcaster.unsubscribe(session_id, queue)
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001
            pass
