"""Central configuration.

Values come from environment variables (or a git-ignored ``.env`` file in the
repository root). Secrets live here and only here: nothing in this module is
ever serialised to the frontend.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ".env"),
        env_prefix="JARVIS_",
        extra="ignore",
    )

    # --- LLM ---------------------------------------------------------------
    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("ANTHROPIC_API_KEY", "JARVIS_ANTHROPIC_API_KEY"),
    )
    model: str = "claude-opus-5-5"
    effort: Effort = "medium"
    max_tokens: int = 64000
    history_messages: int = Field(default=40, ge=2, le=500)
    refusal_fallback: bool = True
    # Phase 4 session summaries (only while memory is on): a cheaper model.
    summary_model: str = "claude-haiku-5-5"
    summary_effort: Effort = "low"

    # --- Persona -------------------------------------------------------------
    assistant_name: str = "JARVIS"
    admin_title: str = "Administrator"

    # --- Server --------------------------------------------------------------
    host: str = "127.0.0.1"
    port: int = 8765
    allowed_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8765",
        "http://127.0.0.1:8765",
    ]

    # --- Voice (Phase 2) --------------------------------------------------------
    models_dir: Path = REPO_ROOT / "models"
    stt_model: str = "base.en"          # folder under models/whisper/
    stt_device: str = "auto"            # auto (GPU if it passes a self-test) | cuda | cpu
    stt_compute_type: str = "auto"      # auto = float16 on GPU, int8 on CPU
    stt_language: str | None = "en"     # None = auto-detect (multilingual models)
    # Phase 4A: on a GPU that passes the self-test, use this more accurate model
    # instead, if it is downloaded ("" = always use stt_model).
    stt_gpu_model: str = "small.en"
    stt_preload: bool = True            # load Whisper in the background at start-up
    tts_default_voice: str = "en_GB-alan-medium"
    recordings_dir: Path = REPO_ROOT / "data" / "recordings"

    # --- Storage -------------------------------------------------------------
    db_path: Path = REPO_ROOT / "data" / "jarvis.db"
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"

    @property
    def llm_configured(self) -> bool:
        return bool(self.anthropic_api_key and self.anthropic_api_key.get_secret_value())


@lru_cache
def get_settings() -> Settings:
    return Settings()
