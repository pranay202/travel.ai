"""Settings from the environment, after the workspace .env is loaded (travel_core.env).

Everything specific to this page starts with WEB_, so it can be capped or switched off without touching the phone line
(voice-gateway has its own CALLS_ENABLED and caps).
"""

from pydantic_settings import BaseSettings, SettingsConfigDict

from travel_core.env import load_env
from travel_core.voice.session import DEEPGRAM_URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    def __init__(self, **values):
        load_env()  # the one .env at the repository root; real environment variables still win
        super().__init__(**values)

    # A conversation spends Deepgram credit, so it needs a signed-in traveller and these guards are on by default.
    web_talk_enabled: bool = True
    web_max_sessions: int = 2
    web_max_session_seconds: int = 600
    web_sessions_per_hour: int = 20  # per client address
    web_codes_per_hour: int = 10  # sign-in emails per client address
    # Host names this server answers to, comma-separated. A public host must be added here on purpose.
    web_allowed_hosts: str = "localhost,127.0.0.1"

    deepgram_api_key: str = ""
    deepgram_url: str = DEEPGRAM_URL  # tests point this at a local fake
    delivery_allowlist: str = ""  # DELIVERY_ALLOWLIST: while set, only these addresses can sign in or get email
    database_url: str = "postgresql://localhost:5432/travel_voice"

    @property
    def allowed_hosts(self) -> list[str]:
        return [h.strip() for h in self.web_allowed_hosts.split(",") if h.strip()]
