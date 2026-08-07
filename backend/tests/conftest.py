from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import get_db
from app.main import create_app
from app.models import Base


@pytest.fixture
def db_session():
    """Fresh in-memory database per test, so tests cannot leak into each other."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,  # keeps one connection so :memory: persists
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def client(db_session):
    app = create_app()

    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    # Bypass lifespan so init_db() does not touch the real database file.
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def signup(client: TestClient, *, company="Acme", email="owner@acme.com", password="password123"):
    response = client.post(
        "/auth/signup",
        json={"company_name": company, "email": email, "password": password},
    )
    assert response.status_code == 201, response.text
    return response.json()


def auth_header(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


@pytest.fixture
def tenant_a(client):
    tokens = signup(client, company="Alpha Corp", email="a@alpha.com")
    return {"tokens": tokens, "headers": auth_header(tokens)}


@pytest.fixture
def tenant_b(client):
    tokens = signup(client, company="Beta Ltd", email="b@beta.com")
    return {"tokens": tokens, "headers": auth_header(tokens)}
