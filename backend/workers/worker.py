"""Background worker.

Polls the tasks table for queued agent work and executes it. Kept deliberately
simple (DB-backed polling) so it runs anywhere without Redis. Swap the claim
logic for RQ/Celery when throughput demands it.

Run with:  python -m workers.worker
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.llm import get_llm
from app.agent.pipeline import AgentError, screen_candidate
from app.core.db import SessionLocal, init_db
from app.models import Candidate, Job, Screening, Task
from app.services import audit

logger = logging.getLogger("worker")

POLL_SECONDS = 2.0


def claim_next_task(db: Session) -> Task | None:
    """Claim one queued task.

    with_for_update(skip_locked) means multiple worker instances can run safely
    against Postgres without picking up the same row. SQLite ignores it, which
    is fine for local single-worker development.
    """
    stmt = select(Task).where(Task.status == "queued").order_by(Task.created_at)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    task = db.scalars(stmt.limit(1)).first()
    if task is None:
        return None

    task.status = "running"
    task.updated_at = datetime.now(timezone.utc)
    db.commit()
    return task


def handle_screen_candidate(db: Session, task: Task) -> dict:
    candidate_id = task.payload.get("candidate_id")
    candidate = db.get(Candidate, candidate_id)
    if candidate is None or candidate.tenant_id != task.tenant_id:
        raise AgentError(f"Candidate {candidate_id} not found for this tenant")

    job = db.get(Job, candidate.job_id)
    if job is None:
        raise AgentError(f"Job {candidate.job_id} not found")

    llm = get_llm()
    result = screen_candidate(
        llm, job_description=job.description, resume_text=candidate.resume_text
    )

    screening = db.scalar(select(Screening).where(Screening.candidate_id == candidate.id))
    if screening is None:
        screening = Screening(tenant_id=task.tenant_id, candidate_id=candidate.id)
        db.add(screening)

    screening.score = result.score
    screening.strengths = result.strengths
    screening.gaps = result.gaps
    screening.reasoning = result.reasoning
    screening.model = getattr(llm, "model_name", "unknown")
    candidate.status = "screened"

    audit.record(
        db,
        tenant_id=task.tenant_id,
        actor="agent",
        action="candidate.screened",
        entity_type="candidate",
        entity_id=candidate.id,
        meta={"score": result.score, "via": "worker"},
    )
    return {"candidate_id": candidate.id, "score": result.score}


HANDLERS = {"screen_candidate": handle_screen_candidate}


def process_task(db: Session, task: Task) -> None:
    handler = HANDLERS.get(task.type)
    try:
        if handler is None:
            raise AgentError(f"No handler registered for task type '{task.type}'")
        task.result = handler(db, task)
        task.status = "done"
        task.error = None
    except Exception as exc:  # noqa: BLE001 - worker must never crash on one task
        logger.exception("task %s failed", task.id)
        task.status = "failed"
        task.error = str(exc)
    finally:
        task.updated_at = datetime.now(timezone.utc)
        db.commit()


def run_once(db: Session) -> bool:
    """Process a single task if one is available. Returns True if work was done."""
    task = claim_next_task(db)
    if task is None:
        return False
    process_task(db, task)
    return True


def main() -> None:  # pragma: no cover - long-running loop
    logging.basicConfig(level=logging.INFO)
    init_db()
    logger.info("worker started")
    while True:
        db = SessionLocal()
        try:
            did_work = run_once(db)
        finally:
            db.close()
        if not did_work:
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":  # pragma: no cover
    main()
