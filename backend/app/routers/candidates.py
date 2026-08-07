from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.llm import get_llm
from app.agent.pipeline import AgentError, draft_outreach, screen_candidate
from app.core.config import get_settings
from app.core.db import get_db
from app.deps import Principal, get_owned_or_404, get_principal, require_role, scoped
from app.models import Candidate, Job, OutreachDraft, Screening
from app.schemas import CandidateCreate, CandidateOut, DraftOut
from app.services import audit
from app.services.extract import ExtractionError, extract_text

router = APIRouter(tags=["candidates"])


def _run_screening(db: Session, candidate: Candidate, job: Job, principal: Principal) -> Screening:
    """Run the agent and persist its output. Shared by create and re-screen."""
    llm = get_llm()
    try:
        result = screen_candidate(
            llm, job_description=job.description, resume_text=candidate.resume_text
        )
    except AgentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    screening = db.scalar(
        select(Screening).where(Screening.candidate_id == candidate.id)
    )
    if screening is None:
        screening = Screening(tenant_id=principal.tenant_id, candidate_id=candidate.id)
        db.add(screening)

    screening.score = result.score
    screening.strengths = result.strengths
    screening.gaps = result.gaps
    screening.reasoning = result.reasoning
    screening.model = getattr(llm, "model_name", "unknown")
    candidate.status = "screened"

    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor="agent",
        action="candidate.screened",
        entity_type="candidate",
        entity_id=candidate.id,
        meta={"score": result.score, "model": screening.model},
    )
    return screening


@router.post(
    "/jobs/{job_id}/candidates",
    response_model=CandidateOut,
    status_code=status.HTTP_201_CREATED,
)
def add_candidate(
    job_id: str,
    payload: CandidateCreate,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> Candidate:
    """Add a candidate from pasted resume text and screen immediately.

    Screening runs inline here for simplicity. In production this is enqueued as
    a task and executed by the worker (see workers/worker.py).
    """
    job = get_owned_or_404(db, Job, job_id, principal)

    candidate = Candidate(
        tenant_id=principal.tenant_id,
        job_id=job.id,
        name=payload.name,
        email=payload.email,
        resume_text=payload.resume_text,
    )
    db.add(candidate)
    db.flush()

    _run_screening(db, candidate, job, principal)
    db.commit()
    db.refresh(candidate)
    return candidate


@router.post(
    "/jobs/{job_id}/candidates/upload",
    response_model=CandidateOut,
    status_code=status.HTTP_201_CREATED,
)
async def upload_candidate(
    job_id: str,
    file: UploadFile,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> Candidate:
    """Upload a resume file (PDF/DOCX/TXT), extract text, then screen."""
    job = get_owned_or_404(db, Job, job_id, principal)
    settings = get_settings()

    data = await file.read()
    if len(data) > settings.max_resume_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Resume exceeds maximum allowed size",
        )
    try:
        text = extract_text(file.filename or "resume.txt", data)
    except ExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    if not text.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No readable text found in the uploaded file",
        )

    candidate = Candidate(
        tenant_id=principal.tenant_id,
        job_id=job.id,
        name=(file.filename or "").rsplit(".", 1)[0],
        resume_text=text,
    )
    db.add(candidate)
    db.flush()
    _run_screening(db, candidate, job, principal)
    db.commit()
    db.refresh(candidate)
    return candidate


@router.get("/candidates/{candidate_id}", response_model=CandidateOut)
def get_candidate(
    candidate_id: str,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> Candidate:
    return get_owned_or_404(db, Candidate, candidate_id, principal)


@router.get("/jobs/{job_id}/candidates", response_model=list[CandidateOut])
def list_candidates(
    job_id: str,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> list[Candidate]:
    get_owned_or_404(db, Job, job_id, principal)
    stmt = scoped(select(Candidate), Candidate, principal).where(
        Candidate.job_id == job_id
    )
    return list(db.scalars(stmt).all())


@router.post(
    "/candidates/{candidate_id}/draft",
    response_model=DraftOut,
    status_code=status.HTTP_201_CREATED,
)
def create_draft(
    candidate_id: str,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> OutreachDraft:
    """Generate an outreach draft. It is queued for approval, never sent."""
    candidate = get_owned_or_404(db, Candidate, candidate_id, principal)
    job = get_owned_or_404(db, Job, candidate.job_id, principal)
    screening = db.scalar(
        select(Screening).where(Screening.candidate_id == candidate.id)
    )

    llm = get_llm()
    try:
        result = draft_outreach(
            llm,
            candidate_name=candidate.name,
            job_title=job.title,
            strengths=screening.strengths if screening else [],
        )
    except AgentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    draft = OutreachDraft(
        tenant_id=principal.tenant_id,
        candidate_id=candidate.id,
        subject=result.subject,
        body=result.body,
        status="pending",
    )
    db.add(draft)
    db.flush()
    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor="agent",
        action="draft.generated",
        entity_type="draft",
        entity_id=draft.id,
    )
    db.commit()
    db.refresh(draft)
    return draft
