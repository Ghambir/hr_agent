from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.security import hash_password
from app.deps import ROLE_RANK
from app.models import Candidate, Job, Screening, Task, Tenant, User
from workers.worker import claim_next_task, run_once

JD = "python fastapi postgresql docker"
RESUME = "python fastapi postgresql docker experience"


def _seed_tenant(db, role="viewer", email="v@x.com"):
    tenant = Tenant(name="Worker Co")
    db.add(tenant)
    db.flush()
    user = User(
        tenant_id=tenant.id,
        email=email,
        password_hash=hash_password("password123"),
        role=role,
    )
    db.add(user)
    db.commit()
    return tenant, user


class TestWorker:
    def test_run_once_returns_false_when_no_tasks(self, db_session):
        assert run_once(db_session) is False

    def test_claim_marks_task_running(self, db_session):
        tenant, _ = _seed_tenant(db_session)
        task = Task(tenant_id=tenant.id, type="screen_candidate", payload={})
        db_session.add(task)
        db_session.commit()

        claimed = claim_next_task(db_session)
        assert claimed is not None
        assert claimed.status == "running"

    def test_worker_screens_candidate_end_to_end(self, db_session):
        tenant, _ = _seed_tenant(db_session)
        job = Job(tenant_id=tenant.id, title="Backend", description=JD)
        db_session.add(job)
        db_session.flush()
        candidate = Candidate(
            tenant_id=tenant.id, job_id=job.id, name="Ravi", resume_text=RESUME
        )
        db_session.add(candidate)
        db_session.flush()
        db_session.add(
            Task(
                tenant_id=tenant.id,
                type="screen_candidate",
                payload={"candidate_id": candidate.id},
            )
        )
        db_session.commit()

        assert run_once(db_session) is True

        task = db_session.scalar(select(Task))
        assert task.status == "done"
        assert task.result["score"] > 0

        screening = db_session.scalar(select(Screening))
        assert screening is not None
        assert screening.reasoning

    def test_unknown_task_type_fails_gracefully(self, db_session):
        """A bad task must be marked failed, not crash the worker."""
        tenant, _ = _seed_tenant(db_session)
        db_session.add(Task(tenant_id=tenant.id, type="does_not_exist", payload={}))
        db_session.commit()

        assert run_once(db_session) is True
        task = db_session.scalar(select(Task))
        assert task.status == "failed"
        assert "No handler" in task.error

    def test_missing_candidate_fails_gracefully(self, db_session):
        tenant, _ = _seed_tenant(db_session)
        db_session.add(
            Task(
                tenant_id=tenant.id,
                type="screen_candidate",
                payload={"candidate_id": "nonexistent"},
            )
        )
        db_session.commit()

        assert run_once(db_session) is True
        assert db_session.scalar(select(Task)).status == "failed"

    def test_worker_will_not_screen_across_tenants(self, db_session):
        """A task from tenant A must never touch tenant B's candidate."""
        tenant_a, _ = _seed_tenant(db_session, email="a@w.com")
        tenant_b, _ = _seed_tenant(db_session, email="b@w.com")

        job = Job(tenant_id=tenant_b.id, title="B Role", description=JD)
        db_session.add(job)
        db_session.flush()
        candidate = Candidate(
            tenant_id=tenant_b.id, job_id=job.id, name="B Person", resume_text=RESUME
        )
        db_session.add(candidate)
        db_session.flush()

        # Task belongs to tenant A but points at tenant B's candidate.
        db_session.add(
            Task(
                tenant_id=tenant_a.id,
                type="screen_candidate",
                payload={"candidate_id": candidate.id},
            )
        )
        db_session.commit()

        run_once(db_session)
        task = db_session.scalar(select(Task))
        assert task.status == "failed"
        assert "not found for this tenant" in task.error


class TestRBAC:
    def test_role_ranking_order(self):
        assert ROLE_RANK["viewer"] < ROLE_RANK["recruiter"] < ROLE_RANK["owner"]

    def _login_as(self, client, db_session, role):
        tenant, user = _seed_tenant(db_session, role=role, email=f"{role}@rbac.com")
        response = client.post(
            "/auth/login", json={"email": f"{role}@rbac.com", "password": "password123"}
        )
        assert response.status_code == 200
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    def test_viewer_cannot_create_job(self, client, db_session):
        headers = self._login_as(client, db_session, "viewer")
        response = client.post(
            "/jobs", json={"title": "Nope", "description": JD}, headers=headers
        )
        assert response.status_code == 403

    def test_viewer_can_read_jobs(self, client, db_session):
        headers = self._login_as(client, db_session, "viewer")
        assert client.get("/jobs", headers=headers).status_code == 200

    @pytest.mark.parametrize("role", ["recruiter", "owner"])
    def test_recruiter_and_owner_can_create_job(self, client, db_session, role):
        headers = self._login_as(client, db_session, role)
        response = client.post(
            "/jobs", json={"title": "Allowed", "description": JD}, headers=headers
        )
        assert response.status_code == 201

    def test_viewer_cannot_approve_draft(self, client, db_session, tenant_a):
        job = client.post(
            "/jobs", json={"title": "Backend", "description": JD},
            headers=tenant_a["headers"],
        ).json()
        candidate = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "X", "resume_text": RESUME},
            headers=tenant_a["headers"],
        ).json()
        draft = client.post(
            f"/candidates/{candidate['id']}/draft", headers=tenant_a["headers"]
        ).json()

        viewer_headers = self._login_as(client, db_session, "viewer")
        response = client.post(
            f"/approvals/{draft['id']}/approve", headers=viewer_headers
        )
        # 403 from the role guard, or 404 because it belongs to another tenant.
        assert response.status_code in (403, 404)
