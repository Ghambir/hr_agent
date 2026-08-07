from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import decode_token
from app.models import User

bearer_scheme = HTTPBearer(auto_error=False)

ROLE_RANK = {"viewer": 0, "recruiter": 1, "owner": 2}


@dataclass(frozen=True)
class Principal:
    """The authenticated caller, always bound to exactly one tenant."""

    user_id: str
    tenant_id: str
    role: str


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> Principal:
    if credentials is None or not credentials.credentials:
        raise _unauthorized()

    claims: dict[str, Any] | None = decode_token(credentials.credentials)
    if claims is None:
        raise _unauthorized("Invalid or expired token")
    if claims.get("type") != "access":
        raise _unauthorized("Refresh token cannot be used for API access")

    user = db.get(User, claims.get("sub"))
    if user is None or not user.is_active:
        raise _unauthorized("User no longer active")

    # Defence in depth: the token's tenant must still match the stored user.
    if user.tenant_id != claims.get("tenant_id"):
        raise _unauthorized("Tenant mismatch")

    return Principal(user_id=user.id, tenant_id=user.tenant_id, role=user.role)


def require_role(minimum: str) -> Callable[[Principal], Principal]:
    """Guard a route behind a minimum role level."""

    threshold = ROLE_RANK[minimum]

    def _dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if ROLE_RANK.get(principal.role, -1) < threshold:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires '{minimum}' role or higher",
            )
        return principal

    return _dependency


T = TypeVar("T")


def scoped(stmt: Select[Any], model: Any, principal: Principal) -> Select[Any]:
    """Apply the tenant filter to a query.

    Every read of tenant-owned data must pass through here. In production this is
    backed by PostgreSQL row-level security as a second line of defence.
    """
    return stmt.where(model.tenant_id == principal.tenant_id)


def get_owned_or_404(db: Session, model: Any, obj_id: str, principal: Principal) -> Any:
    """Fetch a row by id, but only if it belongs to the caller's tenant.

    Returns 404 (not 403) for another tenant's row so the API never reveals
    whether that id exists elsewhere.
    """
    obj = db.get(model, obj_id)
    if obj is None or obj.tenant_id != principal.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{model.__name__} not found",
        )
    return obj
