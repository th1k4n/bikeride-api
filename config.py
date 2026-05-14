from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str = "postgresql://bikerent:bikerent@localhost:5432/bikerent"
    app_host: str = "0.0.0.0"
    app_port: int = 8000


settings = Settings()
