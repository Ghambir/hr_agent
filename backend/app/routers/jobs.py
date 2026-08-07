from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.deps import Principal, get_owned_or_404, get_principal, require_role, scoped
from app.models import Candidate, Job, Screening
from app.schemas import JobCreate, JobOut, RankedCandidate
from app.services import audit

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("", response_model=JobOut, status_code=status.HTTP_201_CREATED)
def create_job(
    payload: JobCreate,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> Job:
    job = Job(
        tenant_id=principal.tenant_id,
        title=payload.title,
        description=payload.description,
        created_by=principal.user_id,
    )
    db.add(job)
    db.flush()
    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor=principal.user_id,
        action="job.created",
        entity_type="job",
        entity_id=job.id,
        meta={"title": job.title},
    )
    db.commit()
    db.refresh(job)
    return job


@router.get("", response_model=list[JobOut])
def list_jobs(
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
) -> list[Job]:
    stmt = scoped(select(Job), Job, principal).order_by(Job.created_at.desc())
    return list(db.scalars(stmt).all())


@router.get("/{job_id}", response_model=JobOut)
def get_job(
    job_id: str,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> Job:
    return get_owned_or_404(db, Job, job_id, principal)


@router.get("/{job_id}/ranking", response_model=list[RankedCandidate])
def ranking(
    job_id: str,
    principal: Principal = Depends(get_principal),
    db: Session = Depends(get_db),
) -> list[RankedCandidate]:
    """Candidates for a job, ranked by agent score (highest first)."""
    get_owned_or_404(db, Job, job_id, principal)

    stmt = (
        select(Candidate, Screening)
        .join(Screening, Screening.candidate_id == Candidate.id)
        .where(Candidate.tenant_id == principal.tenant_id, Candidate.job_id == job_id)
        .order_by(Screening.score.desc())
    )
    return [
        RankedCandidate(
            candidate_id=candidate.id,
            name=candidate.name,
            score=screening.score,
            reasoning=screening.reasoning,
        )
        for candidate, screening in db.execute(stmt).all()
    ]
