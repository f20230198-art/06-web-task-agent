"""Settings from .env."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator

# The project folder.
ROOT = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    """A setting is missing or wrong. The message is safe to show."""


SONNET, HAIKU = "anthropic/claude-sonnet-5.6", "anthropic/claude-haiku-5.5"

# One word in .env (PROFILE) changes the whole setup. Any single setting in .env still wins.
# The judge comes from another company, so it is less likely to share the planner's mistakes.
JUDGE = "google/gemini-4-hydrogen"

PROFILES: dict[str, dict[str, object]] = {
    # One action per call and the full page outline: slowest and dearest.
    "quality": {"model": SONNET, "judge_model": JUDGE, "actions_per_call": 1, "compact_outline": False},
    # The default: fewer calls and smaller pages, with the strong model.
    "balanced": {"model": SONNET, "judge_model": JUDGE},
    # The cheap model works, and the strong one takes over if it struggles.
    "economy": {"model": HAIKU, "judge_model": JUDGE, "fallback_model": SONNET, "block_media": True},
}


class Settings(BaseModel):
    """All settings, with safe limits. Secret ones are hidden when printed."""

    # Accounts.
    openrouter_api_key: SecretStr = SecretStr("")
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_allowed_user_ids: frozenset[int] = frozenset()
    # Models. An empty judge or fallback model means "use MODEL".
    profile: Literal["quality", "balanced", "economy"] = "balanced"
    model: str = SONNET
    judge_model: str = ""
    fallback_model: str = ""
    llm_base_url: str = "https://openrouter.ai/api/v1"
    # Speed and cost.
    actions_per_call: int = Field(5, ge=1, le=10)
    compact_outline: bool = True
    block_media: bool = False
    prompt_cache: bool = True
    reasoning_effort: Literal["", "low", "medium", "high"] = ""  # empty means the model's own default
    # Limits for one task.
    max_steps: int = Field(30, ge=1, le=100)
    max_seconds: int = Field(300, ge=10, le=3600)
    max_cost_usd: float = Field(0.50, gt=0, le=10)
    ask_timeout_seconds: int = Field(300, ge=1, le=3600)
    # Browser: run it here, or connect to one elsewhere, such as in a container.
    headless: bool = True
    browser_cdp_url: str = ""
    runs_dir: Path = ROOT / "runs"

    @field_validator("llm_base_url", "browser_cdp_url")
    @classmethod
    def _safe_address(cls, url: str) -> str:
        """Keys and passwords go to these addresses, so they must be encrypted unless on this computer."""
        if not url:
            return url  # only the browser address may be empty, and then it is not used
        parts = urlsplit(url)
        local = parts.hostname in ("localhost", "127.0.0.1", "::1")
        if not parts.hostname or not (parts.scheme in ("https", "wss") or (parts.scheme in ("http", "ws") and local)):
            raise ValueError("use https, or http on this computer")
        return url


def load_settings(env_file: Path | None = None) -> Settings:
    """Read .env and check every value."""
    load_dotenv(env_file or ROOT / ".env")
    # Collect the settings that are filled in; the rest keep their defaults.
    # A wrong profile name is reported by the check at the end.
    values: dict[str, object] = dict(PROFILES.get(os.environ.get("PROFILE", "").strip() or "balanced", {}))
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
