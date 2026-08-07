from __future__ import annotations

from app.core.security import create_token, decode_token, hash_password, verify_password
from tests.conftest import auth_header, signup


class TestPasswordHashing:
    def test_hash_and_verify_roundtrip(self):
        hashed = hash_password("correct horse battery staple")
        assert hashed != "correct horse battery staple"
        assert verify_password("correct horse battery staple", hashed)

    def test_wrong_password_rejected(self):
        assert not verify_password("wrong", hash_password("right"))

    def test_password_over_72_bytes_does_not_crash(self):
        """bcrypt caps at 72 bytes; we truncate rather than raise."""
        long_password = "x" * 200
        hashed = hash_password(long_password)
        assert verify_password(long_password, hashed)

    def test_malformed_hash_returns_false(self):
        assert not verify_password("anything", "not-a-real-hash")


class TestTokens:
    def test_access_token_carries_tenant_and_role(self):
        token = create_token(user_id="u1", tenant_id="t1", role="owner")
        claims = decode_token(token)
        assert claims["sub"] == "u1"
        assert claims["tenant_id"] == "t1"
        assert claims["role"] == "owner"
        assert claims["type"] == "access"

    def test_tampered_token_rejected(self):
        token = create_token(user_id="u1", tenant_id="t1", role="owner")
        assert decode_token(token[:-3] + "abc") is None

    def test_garbage_token_rejected(self):
        assert decode_token("not.a.token") is None


class TestSignupLogin:
    def test_signup_creates_tenant_and_returns_tokens(self, client):
        tokens = signup(client)
        assert tokens["access_token"]
        assert tokens["refresh_token"]

    def test_duplicate_email_rejected(self, client):
        signup(client, email="dupe@acme.com")
        response = client.post(
            "/auth/signup",
            json={
                "company_name": "Other",
                "email": "dupe@acme.com",
                "password": "password123",
            },
        )
        assert response.status_code == 409

    def test_short_password_rejected(self, client):
        response = client.post(
            "/auth/signup",
            json={"company_name": "X", "email": "x@x.com", "password": "short"},
        )
        assert response.status_code == 422

    def test_login_success(self, client):
        signup(client, email="login@acme.com", password="password123")
        response = client.post(
            "/auth/login", json={"email": "login@acme.com", "password": "password123"}
        )
        assert response.status_code == 200
        assert response.json()["access_token"]

    def test_login_wrong_password_rejected(self, client):
        signup(client, email="login2@acme.com", password="password123")
        response = client.post(
            "/auth/login", json={"email": "login2@acme.com", "password": "wrongpass123"}
        )
        assert response.status_code == 401

    def test_login_unknown_email_gives_same_error(self, client):
        """Must not reveal whether an account exists."""
        response = client.post(
            "/auth/login", json={"email": "nobody@acme.com", "password": "password123"}
        )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid credentials"

    def test_email_is_case_insensitive(self, client):
        signup(client, email="case@acme.com", password="password123")
        response = client.post(
            "/auth/login", json={"email": "CASE@ACME.COM", "password": "password123"}
        )
        assert response.status_code == 200


class TestProtectedRoutes:
    def test_me_requires_token(self, client):
        assert client.get("/auth/me").status_code == 401

    def test_me_returns_current_user(self, client):
        tokens = signup(client, email="me@acme.com")
        response = client.get("/auth/me", headers=auth_header(tokens))
        assert response.status_code == 200
        assert response.json()["email"] == "me@acme.com"
        assert response.json()["role"] == "owner"

    def test_refresh_token_cannot_access_api(self, client):
        """A refresh token must never be accepted as an access token."""
        tokens = signup(client, email="rt@acme.com")
        response = client.get(
            "/auth/me", headers={"Authorization": f"Bearer {tokens['refresh_token']}"}
        )
        assert response.status_code == 401

    def test_refresh_issues_new_pair(self, client):
        tokens = signup(client, email="refresh@acme.com")
        response = client.post(
            "/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
        assert response.status_code == 200
        assert response.json()["access_token"]

    def test_access_token_cannot_be_used_to_refresh(self, client):
        tokens = signup(client, email="ar@acme.com")
        response = client.post(
            "/auth/refresh", json={"refresh_token": tokens["access_token"]}
        )
        assert response.status_code == 401


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
