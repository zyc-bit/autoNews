"""Project-local configuration and OpenAI credential isolation."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from dotenv import dotenv_values, load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from autonews.exceptions import MissingOpenAIConfig

OPENAI_ENV_PREFIXES = ("OPENAI_",)


class AppSettings(BaseSettings):
    """Settings derived only from project defaults plus root `.env`."""

    model_config = SettingsConfigDict(extra="ignore", env_prefix="")

    project_root: Path
    env_path: Path
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    openai_model: str = "gpt-5.5"
    output_dir: Path = Field(default=Path("reports"))
    runtime_dir: Path = Field(default=Path(".runtime"))
    database_path: Path = Field(default=Path(".runtime/autonews.sqlite3"))
    topics_path: Path = Field(default=Path("config/topics.yaml"))
    sources_path: Path = Field(default=Path("config/sources.yaml"))
    supabase_url: str | None = None
    supabase_service_role_key: str | None = None
    # 已对 Supabase 应用 supabase/schema.sql 的新增列后置 True，才写 brief_zh/key_points 等新列。
    supabase_extended_schema: bool = False
    # 多智能体管线调参（可用 .env 覆盖）
    agent_concurrency: int = 6
    triage_cap: int = 60
    deep_dive_limit: int = 20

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
    require_openai_key: bool = True,
) -> AppSettings:
    """Load settings from the project root `.env` and no credential fallback."""

    root = find_project_root(project_root)
    env_path = root / ".env"
    raw_env = _read_env_file(env_path)

    if env_path.exists():
        load_dotenv(env_path, override=True)

    api_key = raw_env.get("OPENAI_API_KEY")
    if require_openai_key and not api_key:
        raise MissingOpenAIConfig(
            "OPENAI_API_KEY must be set in the project root .env for OpenAI agent runs."
        )

    return AppSettings(
        project_root=root,
        env_path=env_path,
        openai_api_key=api_key,
        openai_base_url=raw_env.get("OPENAI_BASE_URL") or None,
        openai_model=raw_env.get("OPENAI_MODEL") or "gpt-5.5",
        output_dir=Path(raw_env.get("AUTO_NEWS_OUTPUT_DIR") or "reports"),
        runtime_dir=Path(raw_env.get("AUTO_NEWS_RUNTIME_DIR") or ".runtime"),
        database_path=Path(
            raw_env.get("AUTO_NEWS_DATABASE_PATH") or ".runtime/autonews.sqlite3"
        ),
        topics_path=Path(raw_env.get("AUTO_NEWS_TOPICS_PATH") or "config/topics.yaml"),
        sources_path=Path(raw_env.get("AUTO_NEWS_SOURCES_PATH") or "config/sources.yaml"),
        supabase_url=raw_env.get("SUPABASE_URL") or None,
        supabase_service_role_key=raw_env.get("SUPABASE_SERVICE_ROLE_KEY") or None,
        supabase_extended_schema=str(raw_env.get("AUTO_NEWS_SUPABASE_EXTENDED") or "").lower()
        in {"1", "true", "yes"},
        agent_concurrency=int(raw_env.get("AUTO_NEWS_AGENT_CONCURRENCY") or 6),
        triage_cap=int(raw_env.get("AUTO_NEWS_TRIAGE_CAP") or 60),
        deep_dive_limit=int(raw_env.get("AUTO_NEWS_DEEP_DIVE_LIMIT") or 20),
    )


def build_openai_env(settings: AppSettings) -> dict[str, str]:
    """Return the allowlisted env passed to the OpenAI Agents SDK."""

    if not settings.openai_api_key:
        raise MissingOpenAIConfig(
            "OPENAI_API_KEY must be set in the project root .env for OpenAI agent runs."
        )

    env = {
        "OPENAI_API_KEY": settings.openai_api_key,
        "OPENAI_MODEL": settings.openai_model,
    }
    if settings.openai_base_url:
        env["OPENAI_BASE_URL"] = _normalize_openai_base_url(settings.openai_base_url)
    return env


def _normalize_openai_base_url(value: str) -> str:
    base_url = value.rstrip("/")
    return base_url if base_url.endswith("/v1") else f"{base_url}/v1"


@contextmanager
def isolated_openai_environment(settings: AppSettings) -> Iterator[dict[str, str]]:
    """Temporarily clear inherited OpenAI env and install project `.env` values."""

    allowed = build_openai_env(settings)
    touched = {
        key: os.environ.get(key)
        for key in list(os.environ)
        if key.startswith(OPENAI_ENV_PREFIXES)
    }
    for key in touched:
        os.environ.pop(key, None)
    os.environ.update(allowed)
    try:
        yield allowed
    finally:
        for key in list(os.environ):
            if key.startswith(OPENAI_ENV_PREFIXES):
                os.environ.pop(key, None)
        for key, value in touched.items():
            if value is not None:
                os.environ[key] = value
