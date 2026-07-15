"""
app/config.py — Application settings loaded from .env file.
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    DATABASE_URL: str = "sqlite:///./ct200.db"
    TINYDB_PATH: str = "./ct200_nosql.json"
    GROQ_API_KEY: str = ""
    GEMINI_API_KEY: str = ""
    LLM_MODEL: str = "gemini-2.0-flash"
    LLM_PROVIDER: str = "gemini"  # "groq" or "gemini"


settings = Settings()
