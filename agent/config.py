"""Settings from .env."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field, SecretStr, ValidationError

# The project folder.
ROOT = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    """A setting is missing or wrong. The message is safe to show."""


class Settings(BaseModel):
    """All settings, with safe limits. Secret ones are hidden when printed."""

    openrouter_api_key: SecretStr = SecretStr("")
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_allowed_user_ids: frozenset[int] = frozenset()
    model: str = "anthropic/claude-sonnet-5.6"
    max_steps: int = Field(30, ge=1, le=100)
    max_seconds: int = Field(300, ge=10, le=3600)
    max_cost_usd: float = Field(0.50, gt=0, le=10)
    ask_timeout_seconds: int = Field(300, ge=1, le=3600)
    headless: bool = True
    runs_dir: Path = ROOT / "runs"


def load_settings(env_file: Path | None = None) -> Settings:
    """Read .env and check every value."""
    load_dotenv(env_file or ROOT / ".env")
    # Collect the settings that are filled in; the rest keep their defaults.
    values: dict[str, object] = {}
    for name in Settings.model_fields:
        raw = os.environ.get(name.upper(), "").strip()
        if raw:
            values[name] = raw
    # Turn "123, 456" into separate IDs.
    ids = values.get("telegram_allowed_user_ids")
    if ids is not None:
        values["telegram_allowed_user_ids"] = [p.strip() for p in str(ids).split(",") if p.strip()]
    # Name the wrong settings without showing their values.
    try:
        return Settings(**values)
    except ValidationError as err:
        names = ", ".join(sorted({str(e["loc"][0]).upper() for e in err.errors()}))
        raise ConfigError(f"Check these settings in .env: {names}") from None
