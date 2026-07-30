"""Project-local configuration and OpenAI credential isolation."""

from __future__ import annotations

import ipaddress
import logging
import os
import stat
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from autonews.exceptions import ConfigError, MissingOpenAIConfig

ENV_PERMISSION_POLICIES = {"off", "warn", "strict"}
SENSITIVE_ENV_KEYS = {
    "OPENAI_API_KEY",
    "OPENAI_WEB_SEARCH_API_KEY",
    "BRAVE_SEARCH_API_KEY",
    "AUTO_NEWS_ADMIN_TOKEN",
}

# 管理员面板口令的最小长度：口令是面板的唯一凭据，短口令可被在线枚举。
MIN_ADMIN_TOKEN_LENGTH = 16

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
    # Transparent TUN DNS may return an RFC 2544 fake IP instead of the public
    # origin address. Empty by default; operators must opt in to their exact
    # local pool so guarded user URLs remain fail-closed elsewhere.
    tun_fake_ip_cidrs: tuple[str, ...] = ()
    contact_email: str | None = None
    semantic_scholar_api_key: str | None = None
    general_search_provider: Literal["auto", "brave", "openai", "gdelt", "off"] = (
        "auto"
    )
    brave_search_api_key: str | None = None
    openai_web_search_api_key: str | None = None
    openai_web_search_model: str = "gpt-5.6-luna"
    env_permission_policy: str = "warn"
    output_dir: Path = Field(default=Path("reports"))
    runtime_dir: Path = Field(default=Path(".runtime"))
    database_path: Path = Field(default=Path(".runtime/autonews.sqlite3"))
    topics_path: Path = Field(default=Path("config/topics.yaml"))
    sources_path: Path = Field(default=Path("config/sources.yaml"))
    # 本地业务库（网页/API 数据底座）：与用户反馈、画像、评论等同库。
    local_web_db_path: Path = Field(default=Path(".runtime/autonews_web.sqlite3"))
    web_static_dir: Path = Field(default=Path("web/out"))
    # 管理员监控与用户管理面板（/admin）的口令。写操作限于全员公告、
    # 注册审核与删除用户；其余运维与配置视图只读。为 None 时所有
    # /api/admin/* 返回 404。
    admin_token: str | None = None
    # 每日追加到报告末尾的探索位条数（0 关闭）。
    web_explore_slots: int = Field(default=2, ge=0, le=20)
    # 个人订阅源通道：每位用户每日最多抓取的个人信息源数（0 关闭个人通道）。
    personal_sources_per_user: int = Field(default=10, ge=0)
    # 旧版个人源补充上限；保留该配置键用于向后兼容，新版的完整个人
    # 日报由下方 daily/core/explicit/explore 配额共同控制。
    personal_items_per_user: int = Field(default=3, ge=0)
    # 「我的专属内容」每日完整版本的目标条数。候选不足时可少于该值。
    personal_daily_limit: int = Field(default=30, ge=1, le=100)
    # 个人推荐候选的最小回溯窗口。公共日报仍由 CLI 的 --since 控制；
    # 当 --since 更长时，个人候选不会反向缩短。
    personal_candidate_lookback_hours: int = Field(default=48, ge=1, le=720)
    # 全员共享的当日重要内容保底位。
    personal_core_slots: int = Field(default=8, ge=0, le=100)
    # 用户明确订阅的信息源或自然语言检索命中保留位。
    personal_explicit_slots: int = Field(default=9, ge=0, le=100)
    # 个人日报探索位，用于避免反馈闭环过快收敛。
    personal_explore_slots: int = Field(default=3, ge=0, le=100)
    # 每个唯一自然语言检索计划的学术 API 回收上限。
    personal_query_limit: int = Field(default=10, ge=1, le=100)
    # 去重后的保存检索对外请求并发上限。各 provider 内部更严格的节流
    # （例如 GDELT 的串行锁）仍会继续生效。
    personal_query_concurrency: int = Field(default=4, ge=1, le=32)
    # 每位用户最多参与当次并集检索的有效保存检索数，防止单用户耗尽配额。
    personal_queries_per_user: int = Field(default=10, ge=0, le=100)
    # 单次 run 最多对外抓取的全员唯一个人源数。0 关闭个人源外部抓取，
    # 但仍保留订阅关系并复用公共源已抓到的内容。
    personal_global_source_limit: int = Field(default=500, ge=0)
    # 单次 run 最多执行的全员唯一外部检索数。0 关闭外部检索，保存检索
    # 仍会匹配公共池和已抓取的共享候选。
    personal_global_query_limit: int = Field(default=200, ge=0)
    # 单次 run 最多送入 analyst 的全员唯一非公共条目数。预算只约束 AI
    # 分析成本；未分到预算的原始条目仍会进入对应用户的个人日报并落库。
    personal_global_analysis_limit: int = Field(default=500, ge=0)
    # Site inbox calendar.  "Yesterday" source-update notices use a complete
    # local calendar day in this timezone, independently of UTC report dates.
    mailbox_timezone: str = "Asia/Shanghai"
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
    agent_timeout_multiplier: float = Field(default=4.0, ge=0.25, le=10.0)
    agent_max_tokens: int = Field(default=16_000, ge=1, le=1_048_576)
    agent_reasoning_effort: Literal["low", "high", "max"] | None = None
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
        "local_web_db_path",
        "web_static_dir",
        mode="after",
    )
    @classmethod
    def absolutize_paths(cls, value: Path, info: Any) -> Path:
        root = info.data.get("project_root")
        if root is None or value.is_absolute():
            return value
        return root / value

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

    @field_validator("tun_fake_ip_cidrs")
    @classmethod
    def validate_tun_fake_ip_cidrs(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        benchmark_space = ipaddress.ip_network("198.18.0.0/15")
        normalized: list[str] = []
        for cidr in value:
            try:
                network = ipaddress.ip_network(cidr.strip(), strict=False)
            except ValueError as exc:
                raise ConfigError(
                    f"AUTO_NEWS_TUN_FAKE_IP_CIDRS contains an invalid CIDR: {cidr}"
                ) from exc
            if not isinstance(network, ipaddress.IPv4Network) or not network.subnet_of(
                benchmark_space
            ):
                raise ConfigError(
                    "AUTO_NEWS_TUN_FAKE_IP_CIDRS only accepts IPv4 subnets of "
                    "198.18.0.0/15"
                )
            normalized.append(str(network))
        return tuple(normalized)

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

    @field_validator("lark_timezone", "mailbox_timezone")
    @classmethod
    def validate_timezone(cls, value: str, info: Any) -> str:
        normalized = value.strip()
        try:
            ZoneInfo(normalized)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            env_name = (
                "AUTO_NEWS_MAILBOX_TIMEZONE"
                if info.field_name == "mailbox_timezone"
                else "AUTO_NEWS_LARK_TIMEZONE"
            )
            raise ConfigError(
                f"{env_name} is not a valid IANA timezone: {normalized}"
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
    lark_base_token = (raw_env.get("AUTO_NEWS_LARK_BASE_TOKEN") or "").strip() or None
    lark_table_id = (raw_env.get("AUTO_NEWS_LARK_TABLE_ID") or "").strip() or None
    lark_wiki_parent_url = (
        raw_env.get("AUTO_NEWS_LARK_WIKI_PARENT_URL") or ""
    ).strip() or None
    if bool(lark_base_token) != bool(lark_table_id):
        raise ConfigError(
            "AUTO_NEWS_LARK_BASE_TOKEN and AUTO_NEWS_LARK_TABLE_ID must be configured together."
        )

    admin_token = (raw_env.get("AUTO_NEWS_ADMIN_TOKEN") or "").strip() or None
    if admin_token is not None and len(admin_token) < MIN_ADMIN_TOKEN_LENGTH:
        raise ConfigError(
            "AUTO_NEWS_ADMIN_TOKEN must be at least "
            f"{MIN_ADMIN_TOKEN_LENGTH} characters long, or left empty to disable "
            "the admin dashboard. Generate one with "
            '`python -c "import secrets; print(secrets.token_urlsafe(32))"`.'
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
        tun_fake_ip_cidrs=tuple(
            part
            for part in (
                raw_env.get("AUTO_NEWS_TUN_FAKE_IP_CIDRS")
                or raw_env.get("AUTONEWS_TUN_FAKE_IP_CIDRS")
                or ""
            )
            .replace(",", " ")
            .split()
            if part
        ),
        contact_email=(
            raw_env.get("AUTO_NEWS_CONTACT_EMAIL")
            or raw_env.get("AUTONEWS_CONTACT_EMAIL")
            or None
        ),
        semantic_scholar_api_key=raw_env.get("SEMANTIC_SCHOLAR_API_KEY") or None,
        general_search_provider=(
            raw_env.get("AUTO_NEWS_GENERAL_SEARCH_PROVIDER") or "auto"
        ).strip().lower(),
        brave_search_api_key=raw_env.get("BRAVE_SEARCH_API_KEY") or None,
        openai_web_search_api_key=(
            raw_env.get("OPENAI_WEB_SEARCH_API_KEY") or None
        ),
        openai_web_search_model=(
            raw_env.get("OPENAI_WEB_SEARCH_MODEL") or "gpt-5.6-luna"
        ),
        env_permission_policy=permission_policy,
        output_dir=Path(raw_env.get("AUTO_NEWS_OUTPUT_DIR") or "reports"),
        runtime_dir=Path(raw_env.get("AUTO_NEWS_RUNTIME_DIR") or ".runtime"),
        database_path=Path(
            raw_env.get("AUTO_NEWS_DATABASE_PATH") or ".runtime/autonews.sqlite3"
        ),
        topics_path=Path(raw_env.get("AUTO_NEWS_TOPICS_PATH") or "config/topics.yaml"),
        sources_path=Path(raw_env.get("AUTO_NEWS_SOURCES_PATH") or "config/sources.yaml"),
        local_web_db_path=Path(
            raw_env.get("AUTO_NEWS_LOCAL_WEB_DB") or ".runtime/autonews_web.sqlite3"
        ),
        web_static_dir=Path(raw_env.get("AUTO_NEWS_WEB_STATIC_DIR") or "web/out"),
        admin_token=admin_token,
        web_explore_slots=int(raw_env.get("AUTO_NEWS_WEB_EXPLORE_SLOTS") or 2),
        personal_sources_per_user=int(
            raw_env.get("AUTO_NEWS_PERSONAL_SOURCES_PER_USER") or 10
        ),
        personal_items_per_user=int(
            raw_env.get("AUTO_NEWS_PERSONAL_ITEMS_PER_USER") or 3
        ),
        personal_daily_limit=int(
            raw_env.get("AUTO_NEWS_PERSONAL_DAILY_LIMIT") or 30
        ),
        personal_candidate_lookback_hours=int(
            raw_env.get("AUTO_NEWS_PERSONAL_CANDIDATE_LOOKBACK_HOURS") or 48
        ),
        personal_core_slots=int(
            raw_env.get("AUTO_NEWS_PERSONAL_CORE_SLOTS") or 8
        ),
        personal_explicit_slots=int(
            raw_env.get("AUTO_NEWS_PERSONAL_EXPLICIT_SLOTS") or 9
        ),
        personal_explore_slots=int(
            raw_env.get("AUTO_NEWS_PERSONAL_EXPLORE_SLOTS") or 3
        ),
        personal_query_limit=int(
            raw_env.get("AUTO_NEWS_PERSONAL_QUERY_LIMIT") or 10
        ),
        personal_query_concurrency=int(
            raw_env.get("AUTO_NEWS_PERSONAL_QUERY_CONCURRENCY") or 4
        ),
        personal_queries_per_user=int(
            raw_env.get("AUTO_NEWS_PERSONAL_QUERIES_PER_USER") or 10
        ),
        personal_global_source_limit=int(
            raw_env.get("AUTO_NEWS_PERSONAL_GLOBAL_SOURCE_LIMIT") or 500
        ),
        personal_global_query_limit=int(
            raw_env.get("AUTO_NEWS_PERSONAL_GLOBAL_QUERY_LIMIT") or 200
        ),
        personal_global_analysis_limit=int(
            raw_env.get("AUTO_NEWS_PERSONAL_GLOBAL_ANALYSIS_LIMIT") or 500
        ),
        mailbox_timezone=(
            raw_env.get("AUTO_NEWS_MAILBOX_TIMEZONE") or "Asia/Shanghai"
        ),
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
            raw_env.get("AUTO_NEWS_AGENT_TIMEOUT_MULTIPLIER") or 4.0
        ),
        agent_max_tokens=int(raw_env.get("AUTO_NEWS_AGENT_MAX_TOKENS") or 16_000),
        agent_reasoning_effort=(
            (raw_env.get("AUTO_NEWS_AGENT_REASONING_EFFORT") or "").strip().lower()
            or None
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
