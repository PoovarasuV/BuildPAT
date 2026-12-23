from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_name: str = "BuildPAT"
    database_url: str = "sqlite:///./data/buildpat.db"
    jwt_secret: str = "development-only-change-me"
    jwt_expire_minutes: int = 10080
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:8b"
    ollama_vision_model: str = ""
    ollama_keep_alive: str = "30m"
    ollama_num_ctx: int = 8192
    ollama_num_predict: int = 900
    upload_dir: str = "./data/uploads"
    max_upload_mb: int = 30
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
if settings.database_url.startswith("sqlite:"):
    db_path = settings.database_url.replace("sqlite:///", "", 1)
    if db_path and db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
