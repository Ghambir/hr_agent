from __future__ import annotations

from pydantic import BaseModel, Field, ValidationError

from app.agent.llm import LLMClient
from app.agent.pipeline import AgentError, _truncate

QUESTION_SYSTEM = """You are preparing a short telephonic screening interview.
Generate 5 to 7 questions tailored to this specific role and candidate.

Return ONLY valid JSON, no prose, no markdown fences:
{"questions": [{"text": "<question>", "competency": "<what it assesses>"}]}

Rules:
- Ask only about skills, experience, availability and role expectations.
- Never ask about age, gender, marital status, family plans, religion, caste,
  nationality, health, disability, or pregnancy. These are unlawful to ask and
  must not appear under any phrasing.
- Keep each question answerable in under 90 seconds by phone.
- Prefer specific probes of claims made in the resume over generic questions."""

EVALUATION_SYSTEM = """You are evaluating a telephonic screening interview transcript.

Return ONLY valid JSON, no prose, no markdown fences:
{
  "overall_score": <integer 0-100>,
  "competencies": [{"name": "<competency>", "score": <0-100>,
                    "evidence": "<what the candidate actually said>"}],
  "strengths": [<up to 4 short strings>],
  "concerns": [<up to 4 short strings>],
  "recommendation": "advance" | "hold" | "reject",
  "reasoning": "<2-4 sentences justifying the recommendation>",
  "suggested_next_step": "<concrete next action for the recruiter>"
}

Rules:
- Ground every competency score in something the candidate actually said. Quote
  or paraphrase their own words as evidence.
- Judge only job-relevant capability. Ignore accent, fluency in any particular
  language, speech pace, and background noise - these are not job criteria and
  are common sources of unfair bias.
- If the transcript is too short or unclear to judge, recommend "hold" and say so.
- You are producing a RECOMMENDATION for a human recruiter, not a decision."""


class InterviewQuestion(BaseModel):
    text: str
    competency: str = ""


class QuestionSet(BaseModel):
    questions: list[InterviewQuestion] = Field(min_length=1, max_length=12)


class Competency(BaseModel):
    name: str
    score: int = Field(ge=0, le=100)
    evidence: str = ""


class InterviewEvaluation(BaseModel):
    overall_score: int = Field(ge=0, le=100)
    competencies: list[Competency] = Field(default_factory=list, max_length=10)
    strengths: list[str] = Field(default_factory=list, max_length=6)
    concerns: list[str] = Field(default_factory=list, max_length=6)
    recommendation: str = Field(pattern="^(advance|hold|reject)$")
    reasoning: str = ""
    suggested_next_step: str = ""


# Minimum transcript length below which evaluation is not attempted. A two-word
# answer cannot support a fair judgement of a person's candidacy.
MIN_TRANSCRIPT_CHARS = 200


def generate_questions(
    llm: LLMClient, *, job_title: str, job_description: str, resume_text: str
) -> QuestionSet:
    user = (
        f"ROLE: {job_title}\n"
        f"---JOB DESCRIPTION---\n{_truncate(job_description, 3000)}\n"
        f"---RESUME---\n{_truncate(resume_text, 3000)}"
    )
    try:
        raw = llm.complete_json(system=QUESTION_SYSTEM, user=user)
        return QuestionSet.model_validate(raw)
    except ValidationError as exc:
        raise AgentError(f"Model returned invalid question schema: {exc}") from exc
    except (ValueError, KeyError) as exc:
        raise AgentError(f"Could not parse model response: {exc}") from exc


def evaluate_interview(
    llm: LLMClient, *, job_title: str, job_description: str, transcript: str
) -> InterviewEvaluation:
    """Evaluate a completed interview transcript.

    Raises AgentError if the transcript is too thin to judge fairly - failing
    loudly is safer than producing a confident score from three seconds of audio.
    """
    if len(transcript.strip()) < MIN_TRANSCRIPT_CHARS:
        raise AgentError(
            "Transcript too short to evaluate fairly; route to a human reviewer"
        )

    user = (
        f"ROLE: {job_title}\n"
        f"---JOB DESCRIPTION---\n{_truncate(job_description, 2000)}\n"
        f"---TRANSCRIPT---\n{_truncate(transcript, 8000)}"
    )
    try:
        raw = llm.complete_json(system=EVALUATION_SYSTEM, user=user)
        return InterviewEvaluation.model_validate(raw)
    except ValidationError as exc:
        raise AgentError(f"Model returned invalid evaluation schema: {exc}") from exc
    except (ValueError, KeyError) as exc:
        raise AgentError(f"Could not parse model response: {exc}") from exc
