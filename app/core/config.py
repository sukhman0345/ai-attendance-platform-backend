from datetime import date
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Application
    app_name: str = "AI Attendance Platform"
    environment: str = "development"
    cors_origins: str = "http://localhost:5173"

    # Data source
    data_backend: Literal["csv", "database"] = "csv"
    csv_data_dir: str = "data/csv"
    database_url: str = "postgresql+asyncpg://postgres:password@localhost:5432/attendance_db"
    database_pool_size: int = 10  # 0 = no connection pooling (used by the tests)
    # At startup, apply new migrations, and load CSV_DATA_DIR if the database is empty (app/db/setup.py)
    database_auto_setup: bool = True
    # Pin "today" (YYYY-MM-DD) for reproducible tests/demos; empty = real date
    reference_date: date | None = None

    # Sign-in. AUTH_SECRET_KEY signs the access tokens: keep it secret, at least 32 characters.
    # Empty is allowed only in development (a random key is used, so a restart signs everyone out).
    auth_secret_key: SecretStr = SecretStr("")
    access_token_expire_minutes: int = 480  # one school day
    login_max_failures: int = 5  # failed sign-ins per username before a lockout
    login_lockout_minutes: int = 15

    # AI provider (OpenAI-compatible). No defaults for model or key:
    # they must come from the environment.
    ai_provider: str = "nvidia"
    ai_model: str = ""
    ai_api_key: SecretStr = SecretStr("")
    ai_base_url: str = "https://integrate.api.nvidia.com/v1"
    ai_temperature: float = 0.2
    ai_max_tokens: int = 1024
    ai_timeout_seconds: int = 60
    ai_max_tool_iterations: int = 6

    # Payment methods an administrator can record, comma-separated
    payment_modes: str = "UPI,Net Banking,Card,Cash,Cheque"

    # School identity and parent email (sent through the Email MCP server, email_mcp/)
    school_name: str = "Demo Public School"
    email_from: str = "School Office <office@school.example.com>"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_security: Literal["none", "starttls", "ssl"] = "none"
    # Second mail server, tried only when the one above fails. Off until host, username
    # and password are set.
    brevo_smtp_host: str = ""
    brevo_smtp_port: int = 2525
    brevo_smtp_username: str = ""
    brevo_smtp_password: SecretStr = SecretStr("")
    brevo_smtp_security: Literal["none", "starttls", "ssl"] = "starttls"
    # Recipient domains that may be emailed ("*" = any). A safety net for development.
    email_allowed_domains: str = "example.com,example.org"

    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    @cached_property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def csv_data_path(self) -> Path:
        """CSV_DATA_DIR, resolved against the backend root when relative."""
        path = Path(self.csv_data_dir)
        return path if path.is_absolute() else BACKEND_ROOT / path

    @property
    def ai_configured(self) -> bool:
        return bool(self.ai_model and self.ai_api_key.get_secret_value())


settings = Settings()
