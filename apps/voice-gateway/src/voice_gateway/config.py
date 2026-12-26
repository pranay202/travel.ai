"""Settings from the environment, after the workspace .env is loaded (travel_core.env). Kill switch and call caps
live here (DUAL-SUBMISSION-PLAN §4). Read once by main.create_app(); handlers get them from app.state.settings.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict

from travel_core.env import load_env
from travel_core.voice.session import DEEPGRAM_URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    def __init__(self, **values):
        load_env()  # the one .env at the repository root; real environment variables still win
        super().__init__(**values)

    # Kill switch: CALLS_ENABLED=false rejects new calls in seconds.
    calls_enabled: bool = True
    max_call_seconds: int = 300  # Cosmicraft cap; Twilio phase uses 480
    max_concurrent_calls: int = 2  # further calls hear "all lines busy" (abuse and credit guard)

    public_host: str = "localhost:8010"  # used to build wss:// Stream URLs and to check webhook signatures
    twilio_auth_token: str = ""
    deepgram_api_key: str = ""
    deepgram_url: str = DEEPGRAM_URL  # tests point this at a local fake
    # The one database (packages/travel-core migrations). Apply them with `uv run travel-core migrate`.
    database_url: str = "postgresql://localhost:5432/travel_voice"
    # Run the traveller courier (email / Telegram) in this process; it still needs SMTP_HOST or TELEGRAM_BOT_TOKEN.
    # DELIVERY=false keeps it off here, e.g. when `travel-core courier` runs on its own.
    delivery: bool = True
