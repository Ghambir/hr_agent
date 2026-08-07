from __future__ import annotations

import pytest

from app.agent.llm import StubLLM, parse_json_response
from app.agent.pipeline import AgentError, draft_outreach, screen_candidate

JD = "python fastapi postgresql docker kubernetes"
STRONG_RESUME = "Experienced with python fastapi postgresql docker and kubernetes"
WEAK_RESUME = "Graphic designer skilled in photoshop and illustration"


class FakeBadLLM:
    """Returns output that violates the schema, to prove validation catches it."""

    model_name = "bad"

    def complete_json(self, *, system: str, user: str) -> dict:
        return {"score": 5000, "reasoning": "out of range"}


class FakeMalformedLLM:
    model_name = "malformed"

    def complete_json(self, *, system: str, user: str) -> dict:
        raise ValueError("Expecting value: line 1 column 1")


class TestJSONParsing:
    def test_plain_json(self):
        assert parse_json_response('{"a": 1}') == {"a": 1}

    def test_strips_markdown_fences(self):
        assert parse_json_response('```json\n{"a": 1}\n```') == {"a": 1}

    def test_strips_bare_fences(self):
        assert parse_json_response('```\n{"a": 2}\n```') == {"a": 2}


class TestScreening:
    def test_strong_match_scores_higher_than_weak(self):
        llm = StubLLM()
        strong = screen_candidate(llm, job_description=JD, resume_text=STRONG_RESUME)
        weak = screen_candidate(llm, job_description=JD, resume_text=WEAK_RESUME)
        assert strong.score > weak.score

    def test_score_within_bounds(self):
        result = screen_candidate(
            StubLLM(), job_description=JD, resume_text=STRONG_RESUME
        )
        assert 0 <= result.score <= 100

    def test_returns_reasoning(self):
        result = screen_candidate(
            StubLLM(), job_description=JD, resume_text=STRONG_RESUME
        )
        assert result.reasoning

    def test_gaps_identified_for_weak_candidate(self):
        result = screen_candidate(StubLLM(), job_description=JD, resume_text=WEAK_RESUME)
        assert result.gaps

    def test_empty_resume_raises(self):
        with pytest.raises(AgentError, match="empty"):
            screen_candidate(StubLLM(), job_description=JD, resume_text="   ")

    def test_out_of_range_score_rejected(self):
        with pytest.raises(AgentError, match="invalid screening schema"):
            screen_candidate(
                FakeBadLLM(), job_description=JD, resume_text=STRONG_RESUME
            )

    def test_malformed_response_rejected(self):
        with pytest.raises(AgentError, match="Could not parse"):
            screen_candidate(
                FakeMalformedLLM(), job_description=JD, resume_text=STRONG_RESUME
            )

    def test_very_long_resume_is_truncated_not_crashed(self):
        result = screen_candidate(
            StubLLM(), job_description=JD, resume_text="python " * 5000
        )
        assert result.score >= 0


class TestDrafting:
    def test_draft_includes_candidate_name(self):
        draft = draft_outreach(
            StubLLM(), candidate_name="Priya", job_title="Backend Engineer",
            strengths=["python"],
        )
        assert "Priya" in draft.body
        assert draft.subject


class TestEndToEndFlow:
    """Full journey: job -> candidate -> screening -> draft -> approval."""

    def test_full_hiring_flow(self, client, tenant_a):
        headers = tenant_a["headers"]

        job = client.post(
            "/jobs", json={"title": "Backend Engineer", "description": JD},
            headers=headers,
        ).json()

        candidate = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "Priya", "resume_text": STRONG_RESUME},
            headers=headers,
        ).json()

        # Screening ran automatically on creation
        assert candidate["screening"] is not None
        assert candidate["screening"]["score"] > 0
        assert candidate["status"] == "screened"

        draft = client.post(
            f"/candidates/{candidate['id']}/draft", headers=headers
        ).json()
        assert draft["status"] == "pending"

        # Nothing is sent until a human approves
        pending = client.get("/approvals", headers=headers).json()
        assert len(pending) == 1

        approved = client.post(
            f"/approvals/{draft['id']}/approve", headers=headers
        ).json()
        assert approved["status"] == "approved"

        assert client.get("/approvals", headers=headers).json() == []

    def test_ranking_orders_by_score_descending(self, client, tenant_a):
        headers = tenant_a["headers"]
        job = client.post(
            "/jobs", json={"title": "Backend", "description": JD}, headers=headers
        ).json()

        for name, resume in [("Weak", WEAK_RESUME), ("Strong", STRONG_RESUME)]:
            client.post(
                f"/jobs/{job['id']}/candidates",
                json={"name": name, "resume_text": resume},
                headers=headers,
            )

        ranking = client.get(f"/jobs/{job['id']}/ranking", headers=headers).json()
        assert [r["name"] for r in ranking] == ["Strong", "Weak"]
        assert ranking[0]["score"] >= ranking[1]["score"]

    def test_approver_can_edit_before_approving(self, client, tenant_a):
        headers = tenant_a["headers"]
        job = client.post(
            "/jobs", json={"title": "Backend", "description": JD}, headers=headers
        ).json()
        candidate = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "Priya", "resume_text": STRONG_RESUME},
            headers=headers,
        ).json()
        draft = client.post(
            f"/candidates/{candidate['id']}/draft", headers=headers
        ).json()

        response = client.post(
            f"/approvals/{draft['id']}/approve",
            json={"subject": "Edited subject", "body": "Edited body"},
            headers=headers,
        )
        assert response.status_code == 200
        assert response.json()["subject"] == "Edited subject"

    def test_cannot_approve_twice(self, client, tenant_a):
        headers = tenant_a["headers"]
        job = client.post(
            "/jobs", json={"title": "Backend", "description": JD}, headers=headers
        ).json()
        candidate = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "Priya", "resume_text": STRONG_RESUME},
            headers=headers,
        ).json()
        draft = client.post(
            f"/candidates/{candidate['id']}/draft", headers=headers
        ).json()

        client.post(f"/approvals/{draft['id']}/approve", headers=headers)
        second = client.post(f"/approvals/{draft['id']}/approve", headers=headers)
        assert second.status_code == 409

    def test_rejected_draft_leaves_queue(self, client, tenant_a):
        headers = tenant_a["headers"]
        job = client.post(
            "/jobs", json={"title": "Backend", "description": JD}, headers=headers
        ).json()
        candidate = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "Priya", "resume_text": STRONG_RESUME},
            headers=headers,
        ).json()
        draft = client.post(
            f"/candidates/{candidate['id']}/draft", headers=headers
        ).json()

        response = client.post(f"/approvals/{draft['id']}/reject", headers=headers)
        assert response.json()["status"] == "rejected"
        assert client.get("/approvals", headers=headers).json() == []

    def test_empty_resume_rejected_by_api(self, client, tenant_a):
        headers = tenant_a["headers"]
        job = client.post(
            "/jobs", json={"title": "Backend", "description": JD}, headers=headers
        ).json()
        response = client.post(
            f"/jobs/{job['id']}/candidates",
            json={"name": "Ghost", "resume_text": ""},
            headers=headers,
        )
        assert response.status_code == 422
