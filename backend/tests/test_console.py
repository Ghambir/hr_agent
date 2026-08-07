from __future__ import annotations


def _setup(client, headers):
    job = client.post("/jobs", json={"title": "Production Supervisor",
        "description": "textile production planning quality control"}, headers=headers).json()
    cand = client.post(f"/jobs/{job['id']}/candidates",
        json={"name": "Ramesh", "resume_text": "textile production planning quality control 8 years"},
        headers=headers).json()
    return job, cand


class TestConsoleReadOnly:
    def test_list_jobs(self, client, tenant_a):
        _setup(client, tenant_a["headers"])
        r = client.post("/console/command", json={"text": "show me my open roles"},
                        headers=tenant_a["headers"]).json()
        assert r["intent"] == "list_jobs"
        assert r["needs_confirmation"] is False
        assert len(r["data"]) == 1

    def test_rank_candidates(self, client, tenant_a):
        _setup(client, tenant_a["headers"])
        r = client.post("/console/command",
                        json={"text": "rank candidates for Production Supervisor"},
                        headers=tenant_a["headers"]).json()
        assert r["intent"] == "rank_candidates"
        assert r["data"][0]["name"] == "Ramesh"

    def test_pending_query(self, client, tenant_a):
        _setup(client, tenant_a["headers"])
        r = client.post("/console/command", json={"text": "what is waiting on me"},
                        headers=tenant_a["headers"]).json()
        assert r["needs_confirmation"] is False

    def test_unrecognised_command_is_helpful(self, client, tenant_a):
        r = client.post("/console/command", json={"text": "make me a sandwich"},
                        headers=tenant_a["headers"]).json()
        assert r["intent"] == "unknown"
        assert r["message"]


class TestConsoleConfirmationGate:
    """A prompt must never dial a candidate on its own."""

    def test_call_requires_confirmation(self, client, tenant_a):
        _setup(client, tenant_a["headers"])
        r = client.post("/console/command", json={"text": "call Ramesh"},
                        headers=tenant_a["headers"]).json()
        assert r["intent"] == "call_candidate"
        assert r["needs_confirmation"] is True
        assert "nothing has been sent or dialled" in r["message"]

    def test_call_creates_no_session(self, client, tenant_a):
        _setup(client, tenant_a["headers"])
        client.post("/console/command", json={"text": "call Ramesh"},
                    headers=tenant_a["headers"])
        activity = client.get("/console/activity", headers=tenant_a["headers"]).json()
        assert activity == []

    def test_unknown_candidate_not_invented(self, client, tenant_a):
        _setup(client, tenant_a["headers"])
        r = client.post("/console/command", json={"text": "call Nonexistent Person"},
                        headers=tenant_a["headers"]).json()
        assert r["needs_confirmation"] is False
        assert "couldn't match" in r["message"]


class TestConsoleActivity:
    def test_activity_empty_initially(self, client, tenant_a):
        assert client.get("/console/activity", headers=tenant_a["headers"]).json() == []

    def test_activity_shows_session(self, client, tenant_a):
        _, cand = _setup(client, tenant_a["headers"])
        client.post(f"/candidates/{cand['id']}/interview",
                    json={"phone_number": "+919876543210"}, headers=tenant_a["headers"])
        act = client.get("/console/activity", headers=tenant_a["headers"]).json()
        assert len(act) == 1
        assert act[0]["candidate_name"] == "Ramesh"
        assert act[0]["status"] == "awaiting_consent"

    def test_activity_is_tenant_scoped(self, client, tenant_a, tenant_b):
        _, cand = _setup(client, tenant_a["headers"])
        client.post(f"/candidates/{cand['id']}/interview",
                    json={"phone_number": "+919876543210"}, headers=tenant_a["headers"])
        assert client.get("/console/activity", headers=tenant_b["headers"]).json() == []

    def test_console_requires_auth(self, client):
        assert client.post("/console/command", json={"text": "hi"}).status_code == 401
