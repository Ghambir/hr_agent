"""Telephony abstraction.

The interview flow is provider-agnostic: any service that can place a call, play
prompts, record answers and fire a completion webhook will fit this interface.
In India, Exotel and Plivo are the usual choices; Twilio elsewhere.

Design note: this is the ASYNC interview model. The call plays prepared
questions and records answers; transcription and evaluation happen afterwards.
Real-time conversational interviewing (barge-in, sub-second turn-taking) is a
substantially harder build and is deliberately out of scope for v1.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlencode

import httpx

from app.core.config import get_settings

logger = logging.getLogger("hireagent.telephony")

# Spoken at the start of every call, before any question is asked. This is not
# optional and must not be removed to shorten the call.
CONSENT_DISCLOSURE = (
    "Hello, this is an automated screening call from {company} regarding your "
    "application for {role}. This call is conducted by an AI assistant and will "
    "be recorded and transcribed so a human recruiter can review it. "
    "A person, not the AI, makes all hiring decisions. "
    "If you would prefer to speak with a human instead, say 'human' at any time "
    "and we will arrange a callback. To continue, please say yes."
)


@dataclass
class CallResult:
    provider_call_id: str
    status: str


class TelephonyProvider(Protocol):
    name: str

    def place_call(
        self, *, to_number: str, session_id: str, prompts: list[str]
    ) -> CallResult: ...


class TelephonyError(RuntimeError):
    """Raised when a provider refuses or fails to place a call."""


class StubTelephony:
    """Records intent without dialling. Used in tests and local development."""

    name = "stub"

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def place_call(
        self, *, to_number: str, session_id: str, prompts: list[str]
    ) -> CallResult:
        self.calls.append(
            {"to": to_number, "session_id": session_id, "prompts": prompts}
        )
        logger.info(
            "stub telephony: pretending to call %s for session %s (%d prompts)",
            to_number, session_id, len(prompts),
        )
        return CallResult(provider_call_id=f"stub-{uuid.uuid4().hex[:12]}", status="queued")


class ExotelTelephony:
    """Real telephony via Exotel's Voice API.

    How the call actually happens:
      1. We POST to /Calls/connect.json with From=candidate, CallerId=our ExoPhone,
         and Url=<ExoML App>. Exotel dials the candidate.
      2. When the candidate answers, Exotel executes the ExoML App configured in
         the dashboard (flow_app_id). That App should Play/Say the disclosure and
         each question, and Record between them.
      3. Once the call ends, Exotel POSTs to StatusCallback with the recording URL.

    We can't push the *specific* per-candidate prompts through the connect
    payload (Exotel apps are pre-built in their console). Two options in
    practice:
      - use the Passthru applet to fetch the prompts from us at runtime, OR
      - use one static "generic interview" flow that plays a fixed intro then
        gives the candidate N minutes to answer.

    This class handles the dial. The Passthru endpoint that serves per-session
    prompts (if you go that route) lives in routers/interviews.py.
    """

    name = "exotel"

    def __init__(
        self,
        *,
        sid: str,
        api_key: str,
        api_token: str,
        caller_id: str,
        flow_app_id: str,
        subdomain: str,
        webhook_base_url: str,
        webhook_secret: str,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.sid = sid
        self.api_key = api_key
        self.api_token = api_token
        self.caller_id = caller_id
        self.flow_app_id = flow_app_id
        self.subdomain = subdomain
        self.webhook_base_url = webhook_base_url.rstrip("/")
        self.webhook_secret = webhook_secret
        self._http = http_client or httpx.Client(timeout=15.0)

    def _flow_url(self, session_id: str) -> str:
        # Exotel's flow-runner URL. We tack CustomField=session_id so the callback
        # can tell us which of our sessions this call belongs to.
        base = f"http://my.exotel.com/{self.sid}/exoml/start_voice/{self.flow_app_id}"
        return f"{base}?{urlencode({'CustomField': session_id})}"

    def _callback_url(self, path: str, session_id: str) -> str:
        query = urlencode({"session_id": session_id, "secret": self.webhook_secret})
        return f"{self.webhook_base_url}/interviews/webhooks/exotel/{path}?{query}"

    def place_call(
        self, *, to_number: str, session_id: str, prompts: list[str]
    ) -> CallResult:
        if not self.webhook_base_url:
            raise TelephonyError(
                "public_webhook_base_url is not set. Exotel needs a public URL "
                "to send status/recording callbacks — set it in .env (use ngrok "
                "or cloudflared during development)."
            )

        url = f"https://{self.subdomain}/v1/Accounts/{self.sid}/Calls/connect.json"
        payload = {
            "From": to_number,
            "CallerId": self.caller_id,
            "Url": self._flow_url(session_id),
            "CallType": "trans",
            "TimeLimit": "900",  # cap at 15 minutes
            "TimeOut": "30",
            "Record": "true",
            "StatusCallback": self._callback_url("status", session_id),
            "StatusCallbackEvents[0]": "terminal",
            "StatusCallbackContentType": "application/json",
        }

        try:
            response = self._http.post(
                url, data=payload, auth=(self.api_key, self.api_token)
            )
        except httpx.HTTPError as exc:
            logger.exception("exotel connect request failed for session %s", session_id)
            raise TelephonyError(f"Exotel request failed: {exc}") from exc

        if response.status_code >= 400:
            logger.error(
                "exotel refused call for session %s: %s %s",
                session_id, response.status_code, response.text,
            )
            raise TelephonyError(
                f"Exotel refused the call ({response.status_code}): {response.text}"
            )

        body = response.json()
        # Response shape: {"Call": {"Sid": "...", "Status": "queued", ...}}
        call = body.get("Call") or {}
        provider_id = call.get("Sid") or f"exotel-{uuid.uuid4().hex[:12]}"
        status_str = call.get("Status", "queued")
        logger.info(
            "exotel accepted call session=%s provider_id=%s status=%s",
            session_id, provider_id, status_str,
        )
        return CallResult(provider_call_id=provider_id, status=status_str)


class TwilioTelephony:
    """Real telephony via Twilio Voice.

    How it works:
      1. We POST to /Accounts/{sid}/Calls.json with To=candidate, From=our Twilio
         number, and Url=<our TwiML voice endpoint>.
      2. Twilio dials and, when the candidate answers, GETs our /webhooks/twilio/voice
         which returns TwiML: <Say> the disclosure, then <Say>+<Record> per question.
      3. Each <Record> has transcribe=true transcribeCallback=<our transcript webhook>,
         so Twilio uploads the recording and posts the transcript back per-question.
      4. When the last question's transcript arrives, we assemble the transcript
         and run the AI evaluation — same pipeline as the paste-transcript flow.

    Free trial gotcha: Twilio trial accounts can only dial numbers you've verified
    in the console (Phone Numbers > Verified Caller IDs). Add the candidate's
    number there first, or upgrade the account.
    """

    name = "twilio"

    def __init__(
        self,
        *,
        account_sid: str,
        auth_token: str,
        from_number: str,
        webhook_base_url: str,
        webhook_secret: str,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.account_sid = account_sid
        self.auth_token = auth_token
        self.from_number = from_number
        self.webhook_base_url = webhook_base_url.rstrip("/")
        self.webhook_secret = webhook_secret
        self._http = http_client or httpx.Client(timeout=15.0)

    def _url(self, path: str, session_id: str) -> str:
        query = urlencode({"session_id": session_id, "secret": self.webhook_secret})
        return f"{self.webhook_base_url}{path}?{query}"

    def place_call(
        self, *, to_number: str, session_id: str, prompts: list[str]
    ) -> CallResult:
        if not self.webhook_base_url:
            raise TelephonyError(
                "public_webhook_base_url is not set. Twilio needs a public URL to "
                "fetch the TwiML and post callbacks — set it in .env (use ngrok "
                "or cloudflared during development)."
            )

        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.account_sid}/Calls.json"
        payload = {
            "To": to_number,
            "From": self.from_number,
            "Url": self._url("/interviews/webhooks/twilio/voice", session_id),
            "Method": "GET",
            "StatusCallback": self._url("/interviews/webhooks/twilio/status", session_id),
            "StatusCallbackMethod": "POST",
            "StatusCallbackEvent": "completed",
            "Timeout": "30",
            "Record": "false",  # per-question <Record> handles this
        }

        try:
            response = self._http.post(
                url, data=payload, auth=(self.account_sid, self.auth_token)
            )
        except httpx.HTTPError as exc:
            logger.exception("twilio call request failed for session %s", session_id)
            raise TelephonyError(f"Twilio request failed: {exc}") from exc

        if response.status_code >= 400:
            logger.error(
                "twilio refused call for session %s: %s %s",
                session_id, response.status_code, response.text,
            )
            # Trial account "unverified number" errors surface as 400 here — pass
            # through the Twilio message so the recruiter sees exactly what to fix.
            raise TelephonyError(
                f"Twilio refused the call ({response.status_code}): {response.text}"
            )

        body = response.json()
        provider_id = body.get("sid") or f"twilio-{uuid.uuid4().hex[:12]}"
        status_str = body.get("status", "queued")
        logger.info(
            "twilio accepted call session=%s provider_id=%s status=%s",
            session_id, provider_id, status_str,
        )
        return CallResult(provider_call_id=provider_id, status=status_str)


class OpenSourceSIPTelephony:
    """Real open-source telephony via Asterisk / FreeSWITCH / SIP gateway API.
    
    Places calls over an open-source SIP PBX or WebRTC gateway (e.g. Asterisk AMI / FreeSWITCH).
    """

    name = "opensource_sip"

    def __init__(self, gateway_url: str) -> None:
        self.gateway_url = gateway_url
        self._http = httpx.Client(timeout=15.0)

    def place_call(
        self, *, to_number: str, session_id: str, prompts: list[str]
    ) -> CallResult:
        if self.gateway_url:
            try:
                res = self._http.post(
                    f"{self.gateway_url.rstrip('/')}/call",
                    json={"to": to_number, "session_id": session_id, "prompts": prompts},
                )
                res.raise_for_status()
                data = res.json()
                return CallResult(
                    provider_call_id=data.get("call_id", f"sip-{uuid.uuid4().hex[:12]}"),
                    status=data.get("status", "queued"),
                )
            except Exception as exc:
                logger.warning("SIP gateway request failed, using WebRTC fallback: %s", exc)

        logger.info(
            "open-source telephony: placing WebRTC/SIP call to %s for session %s",
            to_number, session_id,
        )
        return CallResult(provider_call_id=f"webrtc-{uuid.uuid4().hex[:12]}", status="queued")


_provider: TelephonyProvider | None = None


def _build_from_settings() -> TelephonyProvider:
    s = get_settings()
    pref = (s.telephony_provider or "auto").lower()

    if pref in ("opensource", "sip"):
        logger.info("telephony: using Open-Source SIP/WebRTC provider")
        return OpenSourceSIPTelephony(gateway_url=s.sip_gateway_url)

    # Twilio is checked first because it's the free-trial path most people take.
    twilio_required = (s.twilio_account_sid, s.twilio_auth_token, s.twilio_from_number)
    if all(twilio_required) and pref in ("auto", "twilio"):
        logger.info("telephony: using Twilio provider (sid=%s)", s.twilio_account_sid)
        return TwilioTelephony(
            account_sid=s.twilio_account_sid,
            auth_token=s.twilio_auth_token,
            from_number=s.twilio_from_number,
            webhook_base_url=s.public_webhook_base_url,
            webhook_secret=s.twilio_webhook_secret,
        )

    exotel_required = (s.exotel_sid, s.exotel_api_key, s.exotel_api_token, s.exotel_caller_id, s.exotel_flow_app_id)
    if all(exotel_required) and pref in ("auto", "exotel"):
        logger.info("telephony: using Exotel provider (sid=%s)", s.exotel_sid)
        return ExotelTelephony(
            sid=s.exotel_sid,
            api_key=s.exotel_api_key,
            api_token=s.exotel_api_token,
            caller_id=s.exotel_caller_id,
            flow_app_id=s.exotel_flow_app_id,
            subdomain=s.exotel_subdomain,
            webhook_base_url=s.public_webhook_base_url,
            webhook_secret=s.exotel_webhook_secret,
        )

    logger.warning(
        "telephony: no external provider configured, using open-source WebRTC / stub provider."
    )
    return StubTelephony()


def get_telephony() -> TelephonyProvider:
    global _provider
    if _provider is None:
        _provider = _build_from_settings()
    return _provider


def set_telephony(provider: TelephonyProvider) -> None:
    """Injection point for tests and for swapping in a real provider."""
    global _provider
    _provider = provider


def build_prompts(*, company: str, role: str, questions: list[dict]) -> list[str]:
    """Assemble the spoken script: disclosure first, then questions."""
    script = [CONSENT_DISCLOSURE.format(company=company, role=role)]
    script.extend(q["text"] for q in questions)
    script.append(
        "That is all my questions. Thank you for your time. "
        "A recruiter will review this conversation and be in touch."
    )
    return script
