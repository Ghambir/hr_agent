from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import (
    create_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.deps import Principal, get_principal
from app.models import Tenant, User
from app.schemas import (
    LoginRequest,
    RefreshRequest,
    SignupRequest,
    TokenPair,
    UserOut,
)
from app.services import audit

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_pair(user: User) -> TokenPair:
    return TokenPair(
        access_token=create_token(
            user_id=user.id, tenant_id=user.tenant_id, role=user.role, token_type="access"
        ),
        refresh_token=create_token(
            user_id=user.id, tenant_id=user.tenant_id, role=user.role, token_type="refresh"
        ),
    )


@router.post("/signup", response_model=TokenPair, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, db: Session = Depends(get_db)) -> TokenPair:
    """Create a new tenant with its first user, who becomes the owner."""
    existing = db.scalar(select(User).where(User.email == payload.email.lower()))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email already registered"
        )

    tenant = Tenant(name=payload.company_name)
    db.add(tenant)
    db.flush()  # populate tenant.id before referencing it

    user = User(
        tenant_id=tenant.id,
        email=payload.email.lower(),
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        role="owner",
    )
    db.add(user)
    db.flush()

    audit.record(
        db,
        tenant_id=tenant.id,
        actor=user.id,
        action="tenant.created",
        entity_type="tenant",
        entity_id=tenant.id,
    )
    db.commit()
    db.refresh(user)
    return _issue_pair(user)


@router.post("/login", response_model=TokenPair)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> TokenPair:
    user = db.scalar(select(User).where(User.email == payload.email.lower()))

    # Same error for unknown email and wrong password: never reveal which.
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials"
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled"
        )
    return _issue_pair(user)


@router.post("/refresh", response_model=TokenPair)
def refresh(payload: RefreshRequest, db: Session = Depends(get_db)) -> TokenPair:
    claims = decode_token(payload.refresh_token)
    if claims is None or claims.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )
    user = db.get(User, claims.get("sub"))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User no longer active"
        )
    return _issue_pair(user)


@router.get("/me", response_model=UserOut)
def me(
    principal: Principal = Depends(get_principal), db: Session = Depends(get_db)
) -> User:
    user = db.get(User, principal.user_id)
    if user is None:  # pragma: no cover - guarded by get_principal
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user
