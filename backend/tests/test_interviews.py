from __future__ import annotations

import pytest

from app.agent.interview import (
    MIN_TRANSCRIPT_CHARS,
    evaluate_interview,
    generate_questions,
)
from app.agent.llm import StubLLM
from app.agent.pipeline import AgentError
from app.services.telephony import CONSENT_DISCLOSURE, build_prompts

JD = "python fastapi postgresql docker backend engineering"
RESUME = "python fastapi postgresql docker, 5 years backend engineering"

GOOD_TRANSCRIPT = (
    "Interviewer: Walk me through your most relevant experience. "
    "Candidate: I have spent five years building backend services in Python, "
    "mostly with FastAPI and PostgreSQL. At my last company I owned the payments "
    "service which handled about two hundred requests per second. I containerised "
    "it with Docker and moved it onto managed infrastructure, which cut our "
    "deployment time from an hour to under ten minutes. "
    "Interviewer: Describe a difficult problem you solved. "
    "Candidate: We had a slow query bringing down the reporting dashboard. "
    "I profiled it, found a missing composite index, and restructured the query "
    "to avoid a full table scan. Response time went from twelve seconds to under "
    "four hundred milliseconds. "
    "Interviewer: What is your notice period? "
    "Candidate: I have a thirty day notice period and I am available to start "
    "immediately after that."
)


def _setup_candidate(client, headers):
    job = client.post(
        "/jobs", json={"title": "Backend Engineer", "description": JD}, headers=headers
    ).json()
    candidate = client.post(
        f"/jobs/{job['id']}/candidates",
        json={"name": "Priya", "resume_text": RESUME},
        headers=headers,
    ).json()
    return job, candidate


class TestQuestionGeneration:
    def test_generates_questions(self):
        result = generate_questions(
            StubLLM(), job_title="Backend Engineer",
            job_description=JD, resume_text=RESUME,
        )
        assert len(result.questions) >= 1
        assert all(q.text for q in result.questions)

    def test_questions_carry_competency_labels(self):
        result = generate_questions(
            StubLLM(), job_title="Backend Engineer",
            job_description=JD, resume_text=RESUME,
        )
        assert any(q.competency for q in result.questions)


class TestEvaluation:
    def test_substantive_transcript_evaluated(self):
        result = evaluate_interview(
            StubLLM(), job_title="Backend Engineer",
            job_description=JD, transcript=GOOD_TRANSCRIPT,
        )
        assert 0 <= result.overall_score <= 100
        assert result.recommendation in ("advance", "hold", "reject")
        assert result.reasoning

    def test_competencies_include_evidence(self):
        result = evaluate_interview(
            StubLLM(), job_title="Backend Engineer",
            job_description=JD, transcript=GOOD_TRANSCRIPT,
        )
        assert result.competencies
        assert all(c.evidence for c in result.competencies)

    def test_short_transcript_refused(self):
        """A three-word answer must not produce a confident judgement."""
        with pytest.raises(AgentError, match="too short"):
            evaluate_interview(
                StubLLM(), job_title="Backend Engineer",
                job_description=JD, transcript="Yes. No. Maybe.",
            )

    def test_threshold_is_meaningful(self):
        assert MIN_TRANSCRIPT_CHARS >= 100


class TestConsentDisclosure:
    def test_disclosure_states_ai_and_recording(self):
        text = CONSENT_DISCLOSURE.format(company="Acme", role="Engineer").lower()
        assert "ai" in text
        assert "recorded" in text

    def test_disclosure_offers_human_alternative(self):
        text = CONSENT_DISCLOSURE.format(company="Acme", role="Engineer").lower()
        assert "human" in text

    def test_disclosure_is_first_prompt(self):
        prompts = build_prompts(
            company="Acme", role="Engineer",
            questions=[{"text": "Tell me about yourself."}],
        )
        assert "automated screening call" in prompts[0]
        assert prompts[1] == "Tell me about yourself."


class TestConsentGate:
    """The consent gate is the legal boundary. These must not regress."""

    def test_new_session_awaits_consent(self, client, tenant_a):
        _, candidate = _setup_candidate(client, tenant_a["headers"])
        response = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers=tenant_a["headers"],
        )
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "awaiting_consent"
        assert body["consent_given"] is False
        assert body["questions"]

    def test_call_refused_without_consent(self, client, tenant_a):
        _, candidate = _setup_candidate(client, tenant_a["headers"])
        session = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers=tenant_a["headers"],
        ).json()

        response = client.post(
            f"/interviews/{session['id']}/call", headers=tenant_a["headers"]
        )
        assert response.status_code == 403
        assert "consent" in response.json()["detail"].lower()

    def test_transcript_refused_without_consent(self, client, tenant_a):
        """Never process a recording that should not exist."""
        _, candidate = _setup_candidate(client, tenant_a["headers"])
        session = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers=tenant_a["headers"],
        ).json()

        response = client.post(
            f"/interviews/{session['id']}/transcript",
            json={"transcript": GOOD_TRANSCRIPT},
            headers=tenant_a["headers"],
        )
        assert response.status_code == 403

    def test_declined_consent_blocks_session(self, client, tenant_a):
        _, candidate = _setup_candidate(client, tenant_a["headers"])
        session = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers=tenant_a["headers"],
        ).json()

        declined = client.post(
            f"/interviews/{session['id']}/consent",
            json={"consent_given": False, "method": "email_link"},
            headers=tenant_a["headers"],
        ).json()
        assert declined["status"] == "declined"

        # A refusal is final - it cannot be overwritten with a later "yes".
        retry = client.post(
            f"/interviews/{session['id']}/consent",
            json={"consent_given": True, "method": "verbal"},
            headers=tenant_a["headers"],
        )
        assert retry.status_code == 409

        call = client.post(
            f"/interviews/{session['id']}/call", headers=tenant_a["headers"]
        )
        assert call.status_code == 403

    def test_consent_records_timestamp_and_method(self, client, tenant_a):
        _, candidate = _setup_candidate(client, tenant_a["headers"])
        session = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers=tenant_a["headers"],
        ).json()

        body = client.post(
            f"/interviews/{session['id']}/consent",
            json={"consent_given": True, "method": "email_link"},
            headers=tenant_a["headers"],
        ).json()
        assert body["consent_given"] is True
        assert body["consent_at"] is not None
        assert body["status"] == "scheduled"


class TestFullInterviewFlow:
    def _run_to_report(self, client, headers):
        _, candidate = _setup_candidate(client, headers)
        session = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers=headers,
        ).json()
        client.post(
            f"/interviews/{session['id']}/consent",
            json={"consent_given": True, "method": "email_link"},
            headers=headers,
        )
        call = client.post(f"/interviews/{session['id']}/call", headers=headers).json()
        assert call["status"] == "in_progress"

        report = client.post(
            f"/interviews/{session['id']}/transcript",
            json={"transcript": GOOD_TRANSCRIPT, "duration_seconds": 420},
            headers=headers,
        )
        assert report.status_code == 201, report.text
        return candidate, session, report.json()

    def test_end_to_end_produces_report(self, client, tenant_a):
        _, _, report = self._run_to_report(client, tenant_a["headers"])
        assert report["recommendation"] in ("advance", "hold", "reject")
        assert report["suggested_next_step"]
        assert report["human_decision"] == "pending"

    def test_report_appears_in_pending_review(self, client, tenant_a):
        self._run_to_report(client, tenant_a["headers"])
        pending = client.get(
            "/interviews/pending-review", headers=tenant_a["headers"]
        ).json()
        assert len(pending) == 1

    def test_human_decision_required_and_recorded(self, client, tenant_a):
        candidate, _, report = self._run_to_report(client, tenant_a["headers"])

        decided = client.post(
            f"/interviews/reports/{report['id']}/decide",
            json={"decision": "advanced", "note": "Strong on system design"},
            headers=tenant_a["headers"],
        ).json()
        assert decided["human_decision"] == "advanced"
        assert decided["decision_note"] == "Strong on system design"

        # Candidate state moves only after the human decides.
        updated = client.get(
            f"/candidates/{candidate['id']}", headers=tenant_a["headers"]
        ).json()
        assert updated["status"] == "advanced"

        assert client.get(
            "/interviews/pending-review", headers=tenant_a["headers"]
        ).json() == []

    def test_human_can_override_ai_recommendation(self, client, tenant_a):
        """The AI recommendation is advisory; the human may disagree."""
        _, _, report = self._run_to_report(client, tenant_a["headers"])
        opposite = "rejected" if report["recommendation"] == "advance" else "advanced"

        decided = client.post(
            f"/interviews/reports/{report['id']}/decide",
            json={"decision": opposite, "note": "Recruiter judgement"},
            headers=tenant_a["headers"],
        ).json()
        assert decided["human_decision"] == opposite

    def test_cannot_decide_twice(self, client, tenant_a):
        _, _, report = self._run_to_report(client, tenant_a["headers"])
        client.post(
            f"/interviews/reports/{report['id']}/decide",
            json={"decision": "held"}, headers=tenant_a["headers"],
        )
        second = client.post(
            f"/interviews/reports/{report['id']}/decide",
            json={"decision": "advanced"}, headers=tenant_a["headers"],
        )
        assert second.status_code == 409

    def test_short_transcript_returns_422_not_a_score(self, client, tenant_a):
        _, candidate = _setup_candidate(client, tenant_a["headers"])
        session = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers=tenant_a["headers"],
        ).json()
        client.post(
            f"/interviews/{session['id']}/consent",
            json={"consent_given": True, "method": "sms"},
            headers=tenant_a["headers"],
        )
        response = client.post(
            f"/interviews/{session['id']}/transcript",
            json={"transcript": "Hello? Yes. Bye."},
            headers=tenant_a["headers"],
        )
        assert response.status_code == 422


class TestInterviewTenantIsolation:
    def test_cannot_schedule_interview_for_other_tenant_candidate(
        self, client, tenant_a, tenant_b
    ):
        _, candidate = _setup_candidate(client, tenant_a["headers"])
        response = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers=tenant_b["headers"],
        )
        assert response.status_code == 404

    def test_cannot_consent_on_other_tenant_session(self, client, tenant_a, tenant_b):
        _, candidate = _setup_candidate(client, tenant_a["headers"])
        session = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers=tenant_a["headers"],
        ).json()
        response = client.post(
            f"/interviews/{session['id']}/consent",
            json={"consent_given": True, "method": "sms"},
            headers=tenant_b["headers"],
        )
        assert response.status_code == 404

    def test_pending_review_is_tenant_scoped(self, client, tenant_a, tenant_b):
        flow = TestFullInterviewFlow()
        flow._run_to_report(client, tenant_a["headers"])
        assert client.get(
            "/interviews/pending-review", headers=tenant_b["headers"]
        ).json() == []


class TestRBACOnInterviews:
    def test_viewer_cannot_schedule_interview(self, client, tenant_a, db_session):
        from app.core.security import hash_password
        from app.models import Tenant, User

        _, candidate = _setup_candidate(client, tenant_a["headers"])

        tenant = Tenant(name="Viewer Co")
        db_session.add(tenant)
        db_session.flush()
        db_session.add(
            User(
                tenant_id=tenant.id, email="viewer@iv.com",
                password_hash=hash_password("password123"), role="viewer",
            )
        )
        db_session.commit()

        token = client.post(
            "/auth/login", json={"email": "viewer@iv.com", "password": "password123"}
        ).json()["access_token"]

        response = client.post(
            f"/candidates/{candidate['id']}/interview",
            json={"phone_number": "+919999999999"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code in (403, 404)


class TestStubDispatch:
    """Regression guard: the stub once routed evaluation to question generation
    because both prompts share the phrase 'telephonic screening interview'."""

    def test_evaluation_prompt_routes_to_evaluation(self):
        from app.agent.interview import EVALUATION_SYSTEM

        out = StubLLM().complete_json(
            system=EVALUATION_SYSTEM, user=f"---TRANSCRIPT---{GOOD_TRANSCRIPT}"
        )
        assert "overall_score" in out
        assert "questions" not in out

    def test_question_prompt_routes_to_questions(self):
        from app.agent.interview import QUESTION_SYSTEM

        out = StubLLM().complete_json(system=QUESTION_SYSTEM, user="ROLE: Engineer")
        assert "questions" in out
        assert "overall_score" not in out

    def test_screening_prompt_still_routes_correctly(self):
        from app.agent.pipeline import SCREENING_SYSTEM

        out = StubLLM().complete_json(
            system=SCREENING_SYSTEM, user="jd---RESUME---resume"
        )
        assert "score" in out and "strengths" in out
