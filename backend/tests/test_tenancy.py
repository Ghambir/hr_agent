"""Tenant isolation tests.

These are the most important tests in the suite. A failure here means one
customer can see another customer's candidates - a fatal trust breach.
"""

from __future__ import annotations


def _create_job(client, headers, title="Backend Engineer"):
    response = client.post(
        "/jobs", json={"title": title, "description": "python fastapi postgres"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


class TestTenantIsolation:
    def test_tenants_get_separate_ids(self, tenant_a, tenant_b, client):
        a = client.get("/auth/me", headers=tenant_a["headers"]).json()
        b = client.get("/auth/me", headers=tenant_b["headers"]).json()
        assert a["tenant_id"] != b["tenant_id"]

    def test_job_list_only_shows_own_jobs(self, client, tenant_a, tenant_b):
        _create_job(client, tenant_a["headers"], "Alpha Role")
        _create_job(client, tenant_b["headers"], "Beta Role")

        a_jobs = client.get("/jobs", headers=tenant_a["headers"]).json()
        b_jobs = client.get("/jobs", headers=tenant_b["headers"]).json()

        assert [j["title"] for j in a_jobs] == ["Alpha Role"]
        assert [j["title"] for j in b_jobs] == ["Beta Role"]

    def test_cannot_read_another_tenants_job(self, client, tenant_a, tenant_b):
        job = _create_job(client, tenant_a["headers"], "Secret Role")
        response = client.get(f"/jobs/{job['id']}", headers=tenant_b["headers"])
        # 404 not 403: never confirm the resource exists elsewhere.
        assert response.status_code == 404

    def test_cannot_add_candidate_to_another_tenants_job(
        self, client, tenant_a, tenant_b
    ):
        job = _create_job(client, tenant_a["headers"])
        response = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "Intruder", "resume_text": "python fastapi"},
            headers=tenant_b["headers"],
        )
        assert response.status_code == 404

    def test_cannot_read_another_tenants_candidate(self, client, tenant_a, tenant_b):
        job = _create_job(client, tenant_a["headers"])
        created = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "Alice", "resume_text": "python fastapi postgres"},
            headers=tenant_a["headers"],
        ).json()

        response = client.get(
            f"/candidates/{created['id']}", headers=tenant_b["headers"]
        )
        assert response.status_code == 404

    def test_cannot_approve_another_tenants_draft(self, client, tenant_a, tenant_b):
        job = _create_job(client, tenant_a["headers"])
        candidate = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "Alice", "resume_text": "python fastapi postgres"},
            headers=tenant_a["headers"],
        ).json()
        draft = client.post(
            f"/candidates/{candidate['id']}/draft", headers=tenant_a["headers"]
        ).json()

        response = client.post(
            f"/approvals/{draft['id']}/approve", headers=tenant_b["headers"]
        )
        assert response.status_code == 404

    def test_approval_queue_is_tenant_scoped(self, client, tenant_a, tenant_b):
        job = _create_job(client, tenant_a["headers"])
        candidate = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "Alice", "resume_text": "python fastapi"},
            headers=tenant_a["headers"],
        ).json()
        client.post(f"/candidates/{candidate['id']}/draft", headers=tenant_a["headers"])

        assert len(client.get("/approvals", headers=tenant_a["headers"]).json()) == 1
        assert client.get("/approvals", headers=tenant_b["headers"]).json() == []
