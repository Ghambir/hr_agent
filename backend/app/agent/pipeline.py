from __future__ import annotations

from pydantic import BaseModel, Field, ValidationError

from app.agent.llm import LLMClient

SCREENING_SYSTEM = """You are a hiring screening assistant.
Compare the candidate resume against the job description and assess fit.

Return ONLY valid JSON matching exactly this schema, with no prose and no
markdown fences:
{
  "score": <integer 0-100>,
  "strengths": [<up to 5 short strings>],
  "gaps": [<up to 5 short strings>],
  "reasoning": "<2-3 sentences justifying the score>"
}

Judge only on skills, experience and qualifications relevant to the role.
Do not infer or comment on age, gender, nationality, marital status or any
other protected characteristic."""

DRAFT_SYSTEM = """You are writing a short recruiting outreach email.
Return ONLY valid JSON matching exactly this schema, no prose, no fences:
{"subject": "<short subject line>", "body": "<3-4 sentence email>"}
Be warm, specific and professional. Never promise an offer or a salary."""


class ScreeningResult(BaseModel):
    """Validated agent output. Malformed model responses are rejected here."""

    score: int = Field(ge=0, le=100)
    strengths: list[str] = Field(default_factory=list, max_length=10)
    gaps: list[str] = Field(default_factory=list, max_length=10)
    reasoning: str = ""


class DraftResult(BaseModel):
    subject: str
    body: str


class AgentError(RuntimeError):
    """Raised when the model returns output that cannot be validated."""


def _truncate(text: str, limit: int = 6000) -> str:
    return text if len(text) <= limit else text[:limit] + "\n...[truncated]"


def screen_candidate(
    llm: LLMClient, *, job_description: str, resume_text: str
) -> ScreeningResult:
    """Score one candidate against one job description."""
    if not resume_text.strip():
        raise AgentError("Resume text is empty; nothing to screen")

    user = (
        f"---JOB DESCRIPTION---\n{_truncate(job_description)}\n"
        f"---RESUME---\n{_truncate(resume_text)}"
    )
    try:
        raw = llm.complete_json(system=SCREENING_SYSTEM, user=user)
        return ScreeningResult.model_validate(raw)
    except ValidationError as exc:
        raise AgentError(f"Model returned invalid screening schema: {exc}") from exc
    except (ValueError, KeyError) as exc:
        raise AgentError(f"Could not parse model response: {exc}") from exc


def draft_outreach(
    llm: LLMClient, *, candidate_name: str, job_title: str, strengths: list[str]
) -> DraftResult:
    """Draft outreach for a shortlisted candidate. Never sent automatically."""
    user = (
        f"CANDIDATE_NAME: {candidate_name or 'there'}\n"
        f"ROLE: {job_title}\n"
        f"NOTABLE_STRENGTHS: {', '.join(strengths) or 'general fit'}"
    )
    try:
        raw = llm.complete_json(system=DRAFT_SYSTEM, user=user)
        return DraftResult.model_validate(raw)
    except ValidationError as exc:
        raise AgentError(f"Model returned invalid draft schema: {exc}") from exc
    except (ValueError, KeyError) as exc:
        raise AgentError(f"Could not parse model response: {exc}") from exc
