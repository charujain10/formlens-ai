"""Application settings loaded from environment variables / `.env`.

All configuration (including secrets such as the Gemini API key) lives here so
that the rest of the codebase never reads `os.environ` directly.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ directory — relative data paths are resolved against it so that
# commands behave the same regardless of the current working directory.
BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "FormLens AI API"
    app_env: str = "development"

    # Stored as a comma-separated string so it is easy to set from a shell / .env.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Server-side only — never expose to the frontend or print in logs.
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_temperature: float = 0.1
    gemini_max_tool_rounds: int = 6
    gemini_timeout_ms: int = 45000

    # SQLite files (synthetic data). Usability analytics and engineer-entered
    # values are deliberately stored in two separate databases.
    analytics_db_path: Path = Path("data/analytics.db")
    responses_db_path: Path = Path("data/responses.db")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def analytics_db(self) -> Path:
        return _resolve(self.analytics_db_path)

    @property
    def responses_db(self) -> Path:
        return _resolve(self.responses_db_path)


def _resolve(path: Path) -> Path:
    return path if path.is_absolute() else BACKEND_DIR / path


@lru_cache
def get_settings() -> Settings:
    return Settings()
