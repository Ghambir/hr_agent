from __future__ import annotations

import json
import re
from typing import Any, Protocol

from app.core.config import get_settings


class LLMClient(Protocol):
    """Narrow interface so the pipeline never depends on a concrete provider."""

    def complete_json(self, *, system: str, user: str) -> dict[str, Any]: ...


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json_response(raw: str) -> dict[str, Any]:
    """Models sometimes wrap JSON in markdown fences despite instructions."""
    cleaned = _FENCE.sub("", raw).strip()
    return json.loads(cleaned)


class StubLLM:
    """Deterministic offline client.

    Used in tests and local development so the full pipeline can run without
    network access or API spend. Scores by keyword overlap between the job
    description and the resume - crude, but stable and inspectable.
    """

    model_name = "stub-deterministic"

    def complete_json(self, *, system: str, user: str) -> dict[str, Any]:
        # Markers must be mutually exclusive: both interview prompts contain the
        # phrase "telephonic screening interview", so dispatch on the verb.
        lowered = system.lower()
        if "you are evaluating" in lowered:
            return self._evaluate(user)
        if "you are preparing" in lowered:
            return self._questions(user)
        if "translate a recruiter" in lowered:
            return self._intent(user)
        if "screening assistant" in lowered:
            return self._screen(user)
        return self._draft(user)

    def _intent(self, user: str) -> dict[str, Any]:
        """Keyword intent matching. A real model handles free-form phrasing."""
        t = user.lower()
        if "waiting" in t or "pending" in t:
            intent = "pending_interviews" if "interview" in t else "pending_approvals"
            return {"intent": intent, "args": {}, "restated": f"Show {intent.replace('_', ' ')}."}
        if "call" in t:
            return {"intent": "call_candidate",
                    "args": {"candidate": self._after(t, "call")},
                    "restated": "Place an interview call."}
        if "interview" in t or "schedule" in t:
            return {"intent": "schedule_interview",
                    "args": {"candidate": self._after(t, "interview")},
                    "restated": "Set up an interview."}
        if "rank" in t or "top" in t or "best" in t:
            return {"intent": "rank_candidates", "args": {"job": self._after(t, "for")},
                    "restated": "Rank candidates."}
        if "candidate" in t:
            return {"intent": "list_candidates", "args": {"job": self._after(t, "for")},
                    "restated": "List candidates."}
        if "job" in t or "role" in t:
            return {"intent": "list_jobs", "args": {}, "restated": "List open roles."}
        return {"intent": "unknown", "args": {}, "restated": ""}

    @staticmethod
    def _after(text: str, marker: str) -> str:
        _, _, rest = text.partition(marker)
        return rest.strip(" .?").strip()

    def _questions(self, user: str) -> dict[str, Any]:
        match = re.search(r"ROLE:\s*(.+)", user)
        role = match.group(1).strip() if match else "the role"
        return {
            "questions": [
                {"text": f"Walk me through your most relevant experience for {role}.",
                 "competency": "relevant experience"},
                {"text": "Describe a difficult problem you solved recently and how.",
                 "competency": "problem solving"},
                {"text": "Which tools and technologies do you use day to day?",
                 "competency": "technical depth"},
                {"text": "Tell me about a time you worked with a difficult stakeholder.",
                 "competency": "collaboration"},
                {"text": "What is your notice period and expected compensation?",
                 "competency": "logistics"},
            ]
        }

    def _evaluate(self, user: str) -> dict[str, Any]:
        _, _, transcript = user.partition("---TRANSCRIPT---")
        words = len(transcript.split())
        # Longer, more substantive answers score higher in the stub.
        score = max(0, min(100, round(words / 4)))
        recommendation = "advance" if score >= 60 else "hold" if score >= 35 else "reject"
        return {
            "overall_score": score,
            "competencies": [
                {"name": "relevant experience", "score": score,
                 "evidence": "Based on depth of answers given in the transcript."},
                {"name": "communication", "score": max(0, score - 5),
                 "evidence": "Assessed on clarity and completeness of responses."},
            ],
            "strengths": ["Answered the questions asked"] if score > 40 else [],
            "concerns": ["Answers lacked detail"] if score < 60 else [],
            "recommendation": recommendation,
            "reasoning": (
                f"Transcript contained {words} words of candidate response. "
                "Stub evaluation scores on response substance only."
            ),
            "suggested_next_step": (
                "Schedule a technical round" if recommendation == "advance"
                else "Recruiter to review the recording before deciding"
            ),
        }

    @staticmethod
    def _tokens(text: str) -> set[str]:
        return {w for w in re.findall(r"[a-z]{3,}", text.lower())}

    def _screen(self, user: str) -> dict[str, Any]:
        jd_part, _, resume_part = user.partition("---RESUME---")
        jd, resume = self._tokens(jd_part), self._tokens(resume_part)
        if not jd:
            overlap: set[str] = set()
            score = 0
        else:
            overlap = jd & resume
            score = round(100 * len(overlap) / len(jd))
        missing = sorted(jd - resume)[:5]
        return {
            "score": max(0, min(100, score)),
            "strengths": sorted(overlap)[:5],
            "gaps": missing,
            "reasoning": (
                f"Matched {len(overlap)} of {len(jd)} job description terms in the resume."
            ),
        }

    def _draft(self, user: str) -> dict[str, Any]:
        match = re.search(r"CANDIDATE_NAME:\s*(.+)", user)
        name = match.group(1).strip() if match else "there"
        return {
            "subject": "Following up on your application",
            "body": (
                f"Hi {name},\n\nThanks for applying. Your background looks like a strong "
                "match and we would like to arrange a short call.\n\nBest regards"
            ),
        }


class AnthropicLLM:
    """Real client. Imported lazily so the package works without the SDK."""

    def __init__(self, api_key: str, model: str) -> None:
        self._api_key = api_key
        self.model_name = model

    def complete_json(self, *, system: str, user: str) -> dict[str, Any]:
        from anthropic import Anthropic  # imported here to keep it optional

        client = Anthropic(api_key=self._api_key)
        message = client.messages.create(
            model=self.model_name,
            max_tokens=1024,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        text = "".join(block.text for block in message.content if block.type == "text")
        return parse_json_response(text)


def get_llm() -> LLMClient:
    settings = get_settings()
    if settings.llm_enabled and settings.llm_api_key:
        return AnthropicLLM(settings.llm_api_key, settings.llm_model)
    return StubLLM()
