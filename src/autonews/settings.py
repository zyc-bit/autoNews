"""Project-local configuration and OpenAI credential isolation."""

from __future__ import annotations

import ipaddress
import logging
import os
import stat
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from autonews.exceptions import ConfigError, MissingOpenAIConfig

ENV_PERMISSION_POLICIES = {"off", "warn", "strict"}
SENSITIVE_ENV_KEYS = {
    "OPENAI_API_KEY",
    "SUPABASE_SERVICE_ROLE_KEY",
}

logger = logging.getLogger(__name__)


class AppSettings(BaseSettings):
    """Settings derived only from project defaults plus root `.env`."""

    model_config = SettingsConfigDict(extra="ignore", env_prefix="")

    project_root: Path
    env_path: Path
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    openai_model: str = "gpt-5.5"
    http_proxy: str | None = None
    contact_email: str | None = None
    semantic_scholar_api_key: str | None = None
    env_permission_policy: str = "warn"
    output_dir: Path = Field(default=Path("reports"))
    runtime_dir: Path = Field(default=Path(".runtime"))
    database_path: Path = Field(default=Path(".runtime/autonews.sqlite3"))
    topics_path: Path = Field(default=Path("config/topics.yaml"))
    sources_path: Path = Field(default=Path("config/sources.yaml"))
    supabase_url: str | None = None
    supabase_service_role_key: str | None = None
    supabase_timeout: float = Field(default=90.0, ge=1.0, le=600.0)
    # 已对 Supabase 应用 supabase/schema.sql 的新增列后置 True，才写 brief_zh/key_points 等新列。
    supabase_extended_schema: bool = False
    lark_base_token: str | None = None
    lark_table_id: str | None = None
    lark_wiki_parent_url: str | None = None
    lark_cli_bin: str = "lark-cli"
    lark_identity: str = "user"
    lark_timezone: str = "Asia/Singapore"
    lark_timeout: float = Field(default=300.0, ge=1.0, le=900.0)
    # 多智能体管线调参（可用 .env 覆盖）
    fetch_timeout: float = Field(default=45.0, ge=1.0, le=300.0)
    enrich_timeout: float = Field(default=60.0, ge=1.0, le=600.0)
    agent_timeout_multiplier: float = Field(default=2.0, ge=0.25, le=10.0)
    agent_concurrency: int = Field(default=6, ge=1, le=32)
    triage_cap: int = Field(default=60, ge=1, le=500)
    max_arxiv_ratio: float = Field(default=0.4, ge=0.0, le=1.0)
    min_records: int = Field(default=1, ge=1)
    min_source_success_ratio: float = Field(default=0.5, ge=0.0, le=1.0)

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

    @property
    def lark_enabled(self) -> bool:
        return bool(self.lark_base_token and self.lark_table_id)

    @property
    def lark_wiki_enabled(self) -> bool:
        return bool(self.lark_wiki_parent_url)

    @field_validator("env_permission_policy")
    @classmethod
    def validate_env_permission_policy(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in ENV_PERMISSION_POLICIES:
            options = ", ".join(sorted(ENV_PERMISSION_POLICIES))
            raise ConfigError(f"AUTO_NEWS_ENV_PERMISSION_POLICY must be one of: {options}.")
        return normalized

    @field_validator("lark_identity")
    @classmethod
    def validate_lark_identity(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"user", "bot"}:
            raise ConfigError("AUTO_NEWS_LARK_IDENTITY must be user or bot.")
        return normalized

    @field_validator("lark_cli_bin")
    @classmethod
    def validate_lark_cli_bin(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ConfigError("AUTO_NEWS_LARK_CLI_BIN must not be empty.")
        return normalized

    @field_validator("lark_timezone")
    @classmethod
    def validate_lark_timezone(cls, value: str) -> str:
        normalized = value.strip()
        try:
            ZoneInfo(normalized)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ConfigError(
                f"AUTO_NEWS_LARK_TIMEZONE is not a valid IANA timezone: {normalized}"
            ) from exc
        return normalized

    @field_validator("lark_wiki_parent_url")
    @classmethod
    def validate_lark_wiki_parent_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        parsed = urlsplit(normalized)
        parts = [part for part in parsed.path.split("/") if part]
        if (
            parsed.scheme.lower() != "https"
            or not parsed.netloc
            or "wiki" not in parts
            or parts.index("wiki") == len(parts) - 1
        ):
            raise ConfigError(
                "AUTO_NEWS_LARK_WIKI_PARENT_URL must be an HTTPS /wiki/<node_token> URL."
            )
        return normalized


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


def _is_explicit_loopback_host(hostname: str) -> bool:
    normalized = hostname.rstrip(".").lower()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _validate_openai_base_url(
    value: str,
    *,
    warn_on_plain_http: bool = False,
) -> str:
    """Validate the provider URL and optionally warn about cleartext transport."""

    candidate = value.strip()
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ConfigError("OPENAI_BASE_URL must be an absolute HTTP(S) URL.")
    try:
        parsed.port
    except ValueError as exc:
        raise ConfigError(f"OPENAI_BASE_URL has an invalid port: {exc}") from exc
    if parsed.username or parsed.password:
        raise ConfigError("OPENAI_BASE_URL must not contain embedded credentials.")
    if (
        warn_on_plain_http
        and parsed.scheme == "http"
        and not _is_explicit_loopback_host(parsed.hostname)
    ):
        logger.warning(
            "OPENAI_BASE_URL uses plain HTTP. This is allowed for trusted internal "
            "gateways, but credentials and request content are not transport-encrypted."
        )
    return candidate


def _validate_supabase_url(value: str) -> str:
    """Protect the service-role credential from cleartext transport."""

    candidate = value.strip()
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ConfigError("SUPABASE_URL must be an absolute HTTP(S) URL.")
    if parsed.username or parsed.password:
        raise ConfigError("SUPABASE_URL must not contain embedded credentials.")
    if parsed.scheme == "http" and not _is_explicit_loopback_host(parsed.hostname):
        raise ConfigError(
            "SUPABASE_URL must use HTTPS when SUPABASE_SERVICE_ROLE_KEY is configured; "
            "plain HTTP is allowed only for an explicit loopback host."
        )
    return candidate


def _check_env_file_permissions(
    env_path: Path,
    raw_env: dict[str, str],
    *,
    policy: str,
) -> None:
    """Warn or fail when a POSIX `.env` exposes configured secrets."""

    if policy == "off" or os.name != "posix" or not env_path.is_file():
        return
    if not any(raw_env.get(key) for key in SENSITIVE_ENV_KEYS):
        return

    mode = stat.S_IMODE(env_path.stat().st_mode)
    if mode & 0o077 == 0:
        return
    message = (
        f"{env_path} contains secrets and is readable by group or other users "
        f"(mode {mode:04o}). Run `chmod 600 {env_path}`. Set "
        "AUTO_NEWS_ENV_PERMISSION_POLICY=off to disable this check."
    )
    if policy == "strict":
        raise ConfigError(message)
    logger.warning(message)


def load_project_settings(
    project_root: Path | None = None,
    *,
    require_openai_key: bool = True,
) -> AppSettings:
    """Load settings from the project root `.env` and no credential fallback."""

    root = find_project_root(project_root)
    env_path = root / ".env"
    raw_env = _read_env_file(env_path)

    permission_policy = (
        raw_env.get("AUTO_NEWS_ENV_PERMISSION_POLICY") or "warn"
    ).strip().lower()
    if permission_policy not in ENV_PERMISSION_POLICIES:
        options = ", ".join(sorted(ENV_PERMISSION_POLICIES))
        raise ConfigError(f"AUTO_NEWS_ENV_PERMISSION_POLICY must be one of: {options}.")
    _check_env_file_permissions(env_path, raw_env, policy=permission_policy)

    api_key = raw_env.get("OPENAI_API_KEY")
    if require_openai_key and not api_key:
        raise MissingOpenAIConfig(
            "OPENAI_API_KEY must be set in the project root .env for OpenAI agent runs."
        )
    base_url = raw_env.get("OPENAI_BASE_URL") or None
    if base_url:
        base_url = _validate_openai_base_url(base_url, warn_on_plain_http=True)
    supabase_url = raw_env.get("SUPABASE_URL") or None
    supabase_service_role_key = raw_env.get("SUPABASE_SERVICE_ROLE_KEY") or None
    if supabase_url and supabase_service_role_key:
        supabase_url = _validate_supabase_url(supabase_url)
    lark_base_token = (raw_env.get("AUTO_NEWS_LARK_BASE_TOKEN") or "").strip() or None
    lark_table_id = (raw_env.get("AUTO_NEWS_LARK_TABLE_ID") or "").strip() or None
    lark_wiki_parent_url = (
        raw_env.get("AUTO_NEWS_LARK_WIKI_PARENT_URL") or ""
    ).strip() or None
    if bool(lark_base_token) != bool(lark_table_id):
        raise ConfigError(
            "AUTO_NEWS_LARK_BASE_TOKEN and AUTO_NEWS_LARK_TABLE_ID must be configured together."
        )

    return AppSettings(
        project_root=root,
        env_path=env_path,
        openai_api_key=api_key,
        openai_base_url=base_url,
        openai_model=raw_env.get("OPENAI_MODEL") or "gpt-5.5",
        http_proxy=(
            raw_env.get("AUTO_NEWS_HTTP_PROXY")
            or raw_env.get("AUTONEWS_HTTP_PROXY")
            or None
        ),
        contact_email=(
            raw_env.get("AUTO_NEWS_CONTACT_EMAIL")
            or raw_env.get("AUTONEWS_CONTACT_EMAIL")
            or None
        ),
        semantic_scholar_api_key=raw_env.get("SEMANTIC_SCHOLAR_API_KEY") or None,
        env_permission_policy=permission_policy,
        output_dir=Path(raw_env.get("AUTO_NEWS_OUTPUT_DIR") or "reports"),
        runtime_dir=Path(raw_env.get("AUTO_NEWS_RUNTIME_DIR") or ".runtime"),
        database_path=Path(
            raw_env.get("AUTO_NEWS_DATABASE_PATH") or ".runtime/autonews.sqlite3"
        ),
        topics_path=Path(raw_env.get("AUTO_NEWS_TOPICS_PATH") or "config/topics.yaml"),
        sources_path=Path(raw_env.get("AUTO_NEWS_SOURCES_PATH") or "config/sources.yaml"),
        supabase_url=supabase_url,
        supabase_service_role_key=supabase_service_role_key,
        supabase_timeout=float(raw_env.get("AUTO_NEWS_SUPABASE_TIMEOUT") or 90),
        supabase_extended_schema=str(raw_env.get("AUTO_NEWS_SUPABASE_EXTENDED") or "").lower()
        in {"1", "true", "yes"},
        lark_base_token=lark_base_token,
        lark_table_id=lark_table_id,
        lark_wiki_parent_url=lark_wiki_parent_url,
        lark_cli_bin=raw_env.get("AUTO_NEWS_LARK_CLI_BIN") or "lark-cli",
        lark_identity=raw_env.get("AUTO_NEWS_LARK_IDENTITY") or "user",
        lark_timezone=raw_env.get("AUTO_NEWS_LARK_TIMEZONE") or "Asia/Singapore",
        lark_timeout=float(raw_env.get("AUTO_NEWS_LARK_TIMEOUT") or 300),
        fetch_timeout=float(raw_env.get("AUTO_NEWS_FETCH_TIMEOUT") or 45),
        enrich_timeout=float(raw_env.get("AUTO_NEWS_ENRICH_TIMEOUT") or 60),
        agent_timeout_multiplier=float(
            raw_env.get("AUTO_NEWS_AGENT_TIMEOUT_MULTIPLIER") or 2.0
        ),
        agent_concurrency=int(raw_env.get("AUTO_NEWS_AGENT_CONCURRENCY") or 6),
        triage_cap=int(raw_env.get("AUTO_NEWS_TRIAGE_CAP") or 60),
        max_arxiv_ratio=float(raw_env.get("AUTO_NEWS_MAX_ARXIV_RATIO") or 0.4),
        min_records=int(raw_env.get("AUTO_NEWS_MIN_RECORDS") or 1),
        min_source_success_ratio=float(
            raw_env.get("AUTO_NEWS_MIN_SOURCE_SUCCESS_RATIO") or 0.5
        ),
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
    base_url = _validate_openai_base_url(value).rstrip("/")
    return base_url if base_url.endswith("/v1") else f"{base_url}/v1"
