"""Server-only configuration, loaded independently of the launch directory."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

DEFAULT_PROMPT = (
    "You are AndyAI, a helpful, thoughtful assistant. Give clear, accurate answers, "
    "acknowledge uncertainty, and match the user's language. "
    "Use Markdown when it makes your answer easier to read."
)
DEFAULT_MODELS = {"groq": "openai/gpt-oss-20b", "openai": "gpt-5-mini"}
RESPONSES_URLS = {
    "groq": "https://api.groq.com/openai/v1/responses",
    "openai": "https://api.openai.com/v1/responses",
}


@dataclass(frozen=True)
class Settings:
    api_key: str = field(default="", repr=False)
    provider: str = "groq"
    model: str = ""
    system_prompt: str = DEFAULT_PROMPT
    database_path: Path = field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "andyai.sqlite3")
    secure_cookies: bool = False
    database_url: str = field(default="", repr=False)
    environment: str = "development"
    public_origin: str = ""
    chat_daily_limit: int = 30
    chat_global_daily_limit: int = 250

    def __post_init__(self):
        if self.provider not in DEFAULT_MODELS:
            raise ValueError("AI_PROVIDER must be either groq or openai.")
        if not self.model:
            object.__setattr__(self, "model", DEFAULT_MODELS[self.provider])
        if self.environment not in {"development", "production"}:
            raise ValueError("APP_ENV must be development or production.")
        if self.database_url and urlsplit(self.database_url).scheme not in {"postgres", "postgresql"}:
            raise ValueError("DATABASE_URL must be a PostgreSQL connection URL.")
        if self.public_origin:
            origin = urlsplit(self.public_origin)
            if (origin.scheme not in {"http", "https"} or not origin.hostname or origin.username
                    or origin.password or origin.path not in {"", "/"} or origin.query or origin.fragment):
                raise ValueError("PUBLIC_ORIGIN must be a site origin such as https://andyai.example.com.")
            object.__setattr__(self, "public_origin", self.public_origin.rstrip("/"))
        if self.chat_daily_limit < 1 or self.chat_global_daily_limit < 1:
            raise ValueError("Chat request limits must be positive integers.")
        if self.environment == "production":
            if not self.secure_cookies or not self.public_origin.startswith("https://"):
                raise ValueError("Production requires AUTH_COOKIE_SECURE=true and an HTTPS PUBLIC_ORIGIN.")
            if not self.database_url:
                raise ValueError("Production requires DATABASE_URL so accounts survive host restarts.")

    @property
    def responses_url(self) -> str:
        return RESPONSES_URLS[self.provider]

    @property
    def api_key_env(self) -> str:
        return f"{self.provider.upper()}_API_KEY"

    @property
    def max_output_tokens(self) -> int:
        return 2048 if self.provider == "groq" else 4096

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "Settings":
        load_dotenv(env_file or Path(__file__).resolve().parents[1] / ".env")
        provider = os.getenv("AI_PROVIDER", "groq").strip().lower() or "groq"
        if provider not in DEFAULT_MODELS:
            raise ValueError("AI_PROVIDER must be either groq or openai.")
        return cls(
            api_key=os.getenv(f"{provider.upper()}_API_KEY", "").strip(),
            provider=provider,
            model=os.getenv(f"{provider.upper()}_MODEL", "").strip(),
            system_prompt=os.getenv("SYSTEM_PROMPT", "").strip() or DEFAULT_PROMPT,
            database_path=Path(os.getenv("ANDYAI_DATABASE", "") or Path(__file__).resolve().parents[1] / "data" / "andyai.sqlite3"),
            secure_cookies=os.getenv("AUTH_COOKIE_SECURE", "false").strip().lower() in {"true", "1", "yes"},
            database_url=os.getenv("DATABASE_URL", "").strip(),
            environment=os.getenv("APP_ENV", "development").strip().lower(),
            public_origin=(os.getenv("PUBLIC_ORIGIN", "") or os.getenv("RENDER_EXTERNAL_URL", "")).strip(),
            chat_daily_limit=int(os.getenv("CHAT_DAILY_LIMIT", "30")),
            chat_global_daily_limit=int(os.getenv("CHAT_GLOBAL_DAILY_LIMIT", "250")),
        )
