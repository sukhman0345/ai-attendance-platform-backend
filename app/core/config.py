from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AI Attendance Platform"
    environment: str = "development"
    database_url: str = "postgresql+asyncpg://postgres:password@localhost:5432/attendance_db"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
