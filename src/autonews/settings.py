"""Project-local configuration and Claude credential isolation."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from dotenv import dotenv_values, load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from autonews.exceptions import MissingAnthropicConfig

ALLOWED_CLAUDE_ENV_KEYS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_MODEL",
    "CLAUDE_CONFIG_DIR",
    "CLAUDE_AGENT_SDK_CLIENT_APP",
    "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS",
)

CLAUDE_ENV_PREFIXES = ("ANTHROPIC_", "CLAUDE_")


class AppSettings(BaseSettings):
    """Settings derived only from project defaults plus root `.env`."""

    model_config = SettingsConfigDict(extra="ignore", env_prefix="")

    project_root: Path
    env_path: Path
    anthropic_api_key: str | None = None
    anthropic_base_url: str | None = None
    anthropic_model: str = "sonnet"
    output_dir: Path = Field(default=Path("reports"))
    runtime_dir: Path = Field(default=Path(".runtime"))
    database_path: Path = Field(default=Path(".runtime/autonews.sqlite3"))
    topics_path: Path = Field(default=Path("config/topics.yaml"))
    sources_path: Path = Field(default=Path("config/sources.yaml"))
    supabase_url: str | None = None
    supabase_service_role_key: str | None = None

    @field_validator(
        "output_dir",
        "runtime_dir",
        "database_path",
        "topics_path",
        "sources_path",
        mode="after",
    )
    @classmethod
    def absolutize_paths(cls, value: Path, info: Any) -> Path:
        root = info.data.get("project_root")
        if root is None or value.is_absolute():
            return value
        return root / value

    @property
    def claude_config_dir(self) -> Path:
        return self.runtime_dir / "claude-config"

    @property
    def supabase_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_role_key)


def find_project_root(start: Path | None = None) -> Path:
    """Find the nearest parent containing `.git`, falling back to cwd."""

    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    return current


def _read_env_file(env_path: Path) -> dict[str, str]:
    values = dotenv_values(env_path) if env_path.exists() else {}
    return {key: value for key, value in values.items() if value is not None}


def load_project_settings(
    project_root: Path | None = None,
    *,
    require_anthropic_key: bool = True,
) -> AppSettings:
    """Load settings from the project root `.env` and no credential fallback."""

    root = find_project_root(project_root)
    env_path = root / ".env"
    raw_env = _read_env_file(env_path)

    if env_path.exists():
        load_dotenv(env_path, override=True)

    api_key = raw_env.get("ANTHROPIC_API_KEY")
    if require_anthropic_key and not api_key:
        raise MissingAnthropicConfig(
            "ANTHROPIC_API_KEY must be set in the project root .env for Claude runs."
        )

    return AppSettings(
        project_root=root,
        env_path=env_path,
        anthropic_api_key=api_key,
        anthropic_base_url=raw_env.get("ANTHROPIC_BASE_URL") or None,
        anthropic_model=raw_env.get("ANTHROPIC_MODEL") or "sonnet",
        output_dir=Path(raw_env.get("AUTO_NEWS_OUTPUT_DIR") or "reports"),
        runtime_dir=Path(raw_env.get("AUTO_NEWS_RUNTIME_DIR") or ".runtime"),
        database_path=Path(
            raw_env.get("AUTO_NEWS_DATABASE_PATH") or ".runtime/autonews.sqlite3"
        ),
        topics_path=Path(raw_env.get("AUTO_NEWS_TOPICS_PATH") or "config/topics.yaml"),
        sources_path=Path(raw_env.get("AUTO_NEWS_SOURCES_PATH") or "config/sources.yaml"),
        supabase_url=raw_env.get("SUPABASE_URL") or None,
        supabase_service_role_key=raw_env.get("SUPABASE_SERVICE_ROLE_KEY") or None,
    )


def build_claude_env(settings: AppSettings) -> dict[str, str]:
    """Return the allowlisted env passed to the Claude subprocess."""

    if not settings.anthropic_api_key:
        raise MissingAnthropicConfig(
            "ANTHROPIC_API_KEY must be set in the project root .env for Claude runs."
        )

    settings.claude_config_dir.mkdir(parents=True, exist_ok=True)
    env = {
        "ANTHROPIC_API_KEY": settings.anthropic_api_key,
        "ANTHROPIC_MODEL": settings.anthropic_model,
        "CLAUDE_CONFIG_DIR": str(settings.claude_config_dir),
        "CLAUDE_AGENT_SDK_CLIENT_APP": "autonews/0.1.0",
        # Third-party / Bedrock-backed gateways reject the experimental
        # anthropic-beta headers Claude Code attaches by default (e.g. the
        # newer prompt-caching flag), returning "400 invalid beta flag".
        # Disabling them keeps requests to the plain Messages format. Remove
        # this line if you use the official Anthropic API and want those betas.
        "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
    }
    if settings.anthropic_base_url:
        env["ANTHROPIC_BASE_URL"] = settings.anthropic_base_url
    return env


@contextmanager
def isolated_claude_environment(settings: AppSettings) -> Iterator[dict[str, str]]:
    """Temporarily clear inherited Claude env and install project `.env` values."""

    allowed = build_claude_env(settings)
    touched = {
        key: os.environ.get(key)
        for key in list(os.environ)
        if key.startswith(CLAUDE_ENV_PREFIXES)
    }
    for key in touched:
        os.environ.pop(key, None)
    os.environ.update(allowed)
    try:
        yield allowed
    finally:
        for key in list(os.environ):
            if key.startswith(CLAUDE_ENV_PREFIXES):
                os.environ.pop(key, None)
        for key, value in touched.items():
            if value is not None:
                os.environ[key] = value
