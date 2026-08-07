from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.deps import Principal, get_owned_or_404, get_principal, require_role, scoped
from app.models import OutreachDraft
from app.schemas import ApprovalDecision, DraftOut
from app.services import audit

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("", response_model=list[DraftOut])
def list_pending(
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
) -> list[OutreachDraft]:
    """Everything waiting on a human decision."""
    stmt = (
        scoped(select(OutreachDraft), OutreachDraft, principal)
        .where(OutreachDraft.status == "pending")
        .order_by(OutreachDraft.created_at.asc())
    )
    return list(db.scalars(stmt).all())


def _decide(
    db: Session,
    draft_id: str,
    principal: Principal,
    decision: str,
    edits: ApprovalDecision | None = None,
) -> OutreachDraft:
    draft = get_owned_or_404(db, OutreachDraft, draft_id, principal)

    if draft.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Draft already {draft.status}",
        )

    before = {"subject": draft.subject, "body": draft.body}

    # A recruiter may edit the agent's text as part of approving it.
    if edits is not None:
        if edits.subject is not None:
            draft.subject = edits.subject
        if edits.body is not None:
            draft.body = edits.body

    draft.status = decision
    draft.decided_by = principal.user_id
    draft.decided_at = datetime.now(timezone.utc)

    audit.record(
        db,
        tenant_id=principal.tenant_id,
        actor=principal.user_id,
        action=f"draft.{decision}",
        entity_type="draft",
        entity_id=draft.id,
        meta={
            "before": before,
            "after": {"subject": draft.subject, "body": draft.body},
        },
    )
    db.commit()
    db.refresh(draft)
    return draft


@router.post("/{draft_id}/approve", response_model=DraftOut)
def approve(
    draft_id: str,
    edits: ApprovalDecision | None = None,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> OutreachDraft:
    return _decide(db, draft_id, principal, "approved", edits)


@router.post("/{draft_id}/reject", response_model=DraftOut)
def reject(
    draft_id: str,
    principal: Principal = Depends(require_role("recruiter")),
    db: Session = Depends(get_db),
) -> OutreachDraft:
    return _decide(db, draft_id, principal, "rejected")
