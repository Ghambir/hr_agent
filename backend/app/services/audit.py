from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog


def record(
    db: Session,
    *,
    tenant_id: str,
    actor: str,
    action: str,
    entity_type: str = "",
    entity_id: str | None = None,
    meta: dict[str, Any] | None = None,
) -> AuditLog:
    """Append an immutable audit entry.

    Callers are responsible for committing; this keeps the audit write inside the
    same transaction as the action it describes, so the two cannot diverge.
    """
    entry = AuditLog(
        tenant_id=tenant_id,
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        meta=meta or {},
    )
    db.add(entry)
    return entry
