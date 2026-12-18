from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env")

    resume_path: Path = BACKEND_DIR / "resume.txt"
    candidate_years: int = 6
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "qwen3:14b"
    # Context window in tokens. Prompts are trimmed to fit it. Raising it lets
    # long postings through whole but costs VRAM.
    ollama_num_ctx: int = 8192
    peraton_api_key: str | None = None
    # Host headers the API answers to. Blocks DNS rebinding.
    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]
    # Origins allowed to read API responses cross-origin. Empty because the
    # frontend goes through Vite's same-origin /api proxy.
    cors_origins: list[str] = []

    def resolved_resume_path(self) -> Path:
        return (
            self.resume_path
            if self.resume_path.is_absolute()
            else BACKEND_DIR / self.resume_path
        )


@lru_cache
def get_settings() -> Settings:
    """The app's settings, read from the environment and backend/.env on first
    use (not at import). Use as a FastAPI dependency: Depends(get_settings)."""

    return Settings()
