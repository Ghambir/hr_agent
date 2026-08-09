from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration, loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "HireAgent"
    environment: str = "development"

    # Database. Postgres in prod, SQLite for local/dev/tests.
    database_url: str = "sqlite:///./hireagent.db"

    # Auth
    jwt_secret: str = "dev-secret-change-me"
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 14

    # LLM
    llm_api_key: str = ""
    llm_model: str = "claude-sonnet-4-6"
    llm_enabled: bool = False  # False => deterministic stub, used in tests

    # Limits
    max_resume_bytes: int = 5 * 1024 * 1024

    # Telephony (Exotel). All five must be set to switch off the stub provider.
    # sid / api_key / api_token come from Exotel dashboard > API Settings.
    # caller_id is the ExoPhone (virtual number) that will show on the candidate's
    # handset. flow_app_id is the ExoML App that plays the interview prompts.
    exotel_sid: str = ""
    exotel_api_key: str = ""
    exotel_api_token: str = ""
    exotel_caller_id: str = ""
    exotel_flow_app_id: str = ""
    exotel_subdomain: str = "api.exotel.com"  # or api.in.exotel.com for the Singapore cluster
    # Public URL where our /interviews/webhooks/exotel/* endpoints are reachable.
    # Exotel needs to hit this from the internet, so during dev use ngrok/cloudflared.
    public_webhook_base_url: str = ""
    # Public URL of the FRONTEND app (browser-facing). Used to build candidate
    # interview links like {public_app_url}/interview/<token>. During dev run
    # `ngrok http 5173` and paste the https URL here. If empty, the copy button
    # falls back to whatever origin the recruiter is on — fine for local demos,
    # useless for real candidates.
    public_app_url: str = ""
    # Shared secret Exotel sends back as a query param so we can trust the callback.
    exotel_webhook_secret: str = ""

    # Telephony (Twilio). Free trial + $15 credit at signup — good for testing.
    # Trial accounts can only dial numbers you've verified in the Twilio console.
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    # Voice for <Say>. Polly.Aditi is Indian English; Polly.Joanna is US English.
    twilio_voice: str = "Polly.Aditi"
    # Shared secret echoed on Twilio callback URLs so we can trust the source.
    twilio_webhook_secret: str = ""

    # Open-Source Telephony (Asterisk / FreeSWITCH / SIP / WebRTC)
    telephony_provider: str = "auto"  # "auto", "twilio", "exotel", "opensource", "sip"
    sip_gateway_url: str = ""         # e.g., "http://localhost:5060" for Asterisk / FreeSWITCH REST API


@lru_cache
def get_settings() -> Settings:
    return Settings()
