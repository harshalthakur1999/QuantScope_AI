from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = (
        "postgresql+psycopg://quantscope_admin:quantscope_dev_2026@localhost:5432/quantscope_ai"
    )
    raw_data_dir: Path = Path("E:/QuantScope_AI/data/raw")
    log_level: str = "INFO"

    model_config = SettingsConfigDict(env_file="E:/QuantScope_AI/.env", extra="ignore")


settings = Settings()