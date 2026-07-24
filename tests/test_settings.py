from __future__ import annotations

import os

import pytest
from pydantic import ValidationError

from autonews.exceptions import ConfigError, MissingOpenAIConfig
from autonews.settings import (
    build_openai_env,
    load_project_settings,
)


def test_project_env_is_loaded_without_mutating_shell(project_root, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "shell-key")
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "OPENAI_BASE_URL=https://gateway.example/v1\n"
        "OPENAI_MODEL=gpt-5.5\n",
        encoding="utf-8",
    )

    settings = load_project_settings(project_root)

    assert settings.openai_api_key == "project-key"
    assert os.environ["OPENAI_API_KEY"] == "shell-key"
    env = build_openai_env(settings)
    assert env["OPENAI_API_KEY"] == "project-key"
    assert env["OPENAI_BASE_URL"] == "https://gateway.example/v1"
    assert env["OPENAI_MODEL"] == "gpt-5.5"


def test_missing_project_key_ignores_shell_credentials(project_root, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "shell-key")
    (project_root / ".env").write_text("OPENAI_MODEL=gpt-5.5\n", encoding="utf-8")

    with pytest.raises(MissingOpenAIConfig):
        load_project_settings(project_root)


def test_openai_base_url_appends_v1(project_root):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "OPENAI_BASE_URL=https://gateway.example\n"
        "OPENAI_MODEL=gpt-5.5\n",
        encoding="utf-8",
    )

    env = build_openai_env(load_project_settings(project_root))

    assert env["OPENAI_BASE_URL"] == "https://gateway.example/v1"


def test_openai_base_url_allows_plain_http_with_warning(project_root, caplog):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "OPENAI_BASE_URL=http://gateway.example/v1\n",
        encoding="utf-8",
    )

    env = build_openai_env(load_project_settings(project_root))

    assert env["OPENAI_BASE_URL"] == "http://gateway.example/v1"
    assert "plain HTTP" in caplog.text


def test_non_ai_settings_can_load_and_build_plain_http_provider(project_root, caplog):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "OPENAI_BASE_URL=http://gateway.example/v1\n",
        encoding="utf-8",
    )

    settings = load_project_settings(project_root, require_openai_key=False)

    env = build_openai_env(settings)

    assert env["OPENAI_BASE_URL"] == "http://gateway.example/v1"
    assert "plain HTTP" in caplog.text


@pytest.mark.parametrize(
    "base_url",
    [
        "http://localhost:8000",
        "http://127.0.0.1:8000/v1",
        "http://[::1]:8000",
    ],
)
def test_openai_base_url_allows_explicit_loopback_http(project_root, base_url):
    (project_root / ".env").write_text(
        f"OPENAI_API_KEY=project-key\nOPENAI_BASE_URL={base_url}\n",
        encoding="utf-8",
    )

    env = build_openai_env(load_project_settings(project_root))

    assert env["OPENAI_BASE_URL"].endswith("/v1")


def test_settings_load_proxy_and_publish_thresholds(project_root):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "AUTO_NEWS_HTTP_PROXY=http://proxy.example:8080\n"
        "AUTO_NEWS_CONTACT_EMAIL=alerts@example.com\n"
        "SEMANTIC_SCHOLAR_API_KEY=scholar-key\n"
        "AUTO_NEWS_MIN_RECORDS=12\n"
        "AUTO_NEWS_MIN_SOURCE_SUCCESS_RATIO=0.65\n"
        "AUTO_NEWS_MAX_ARXIV_RATIO=0.35\n"
        "AUTO_NEWS_FETCH_TIMEOUT=75\n"
        "AUTO_NEWS_ENRICH_TIMEOUT=120\n"
        "AUTO_NEWS_AGENT_TIMEOUT_MULTIPLIER=3\n"
        "AUTO_NEWS_AGENT_MAX_TOKENS=24000\n"
        "AUTO_NEWS_AGENT_REASONING_EFFORT=HIGH\n",
        encoding="utf-8",
    )

    settings = load_project_settings(project_root)

    assert settings.http_proxy == "http://proxy.example:8080"
    assert settings.contact_email == "alerts@example.com"
    assert settings.semantic_scholar_api_key == "scholar-key"
    assert settings.min_records == 12
    assert settings.min_source_success_ratio == 0.65
    assert settings.max_arxiv_ratio == 0.35
    assert settings.fetch_timeout == 75
    assert settings.enrich_timeout == 120
    assert settings.agent_timeout_multiplier == 3
    assert settings.agent_max_tokens == 24_000
    assert settings.agent_reasoning_effort == "high"


def test_timeout_defaults_are_relaxed(project_root):
    settings = load_project_settings(project_root, require_openai_key=False)

    assert settings.fetch_timeout == 45
    assert settings.enrich_timeout == 60
    assert settings.agent_timeout_multiplier == 4
    assert settings.agent_max_tokens == 16_000
    assert settings.agent_reasoning_effort is None
    assert settings.lark_timeout == 300


def test_lark_base_settings_enable_sync(project_root):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_BASE_TOKEN=base-token\n"
        "AUTO_NEWS_LARK_TABLE_ID=tbl_daily\n"
        "AUTO_NEWS_LARK_CLI_BIN=/opt/lark-cli\n"
        "AUTO_NEWS_LARK_IDENTITY=user\n"
        "AUTO_NEWS_LARK_TIMEZONE=Asia/Singapore\n"
        "AUTO_NEWS_LARK_TIMEOUT=600\n",
        encoding="utf-8",
    )

    settings = load_project_settings(project_root, require_openai_key=False)

    assert settings.lark_enabled is True
    assert settings.lark_base_token == "base-token"
    assert settings.lark_table_id == "tbl_daily"
    assert settings.lark_cli_bin == "/opt/lark-cli"
    assert settings.lark_identity == "user"
    assert settings.lark_timezone == "Asia/Singapore"
    assert settings.lark_timeout == 600


def test_lark_base_settings_require_token_and_table_together(project_root):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_BASE_TOKEN=base-token\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="must be configured together"):
        load_project_settings(project_root, require_openai_key=False)


def test_lark_wiki_settings_enable_independently(project_root):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_WIKI_PARENT_URL="
        "https://tenant.feishu.cn/wiki/wik_parent?from=copy\n",
        encoding="utf-8",
    )

    settings = load_project_settings(project_root, require_openai_key=False)

    assert settings.lark_wiki_enabled is True
    assert settings.lark_enabled is False
    assert settings.lark_wiki_parent_url == (
        "https://tenant.feishu.cn/wiki/wik_parent?from=copy"
    )


def test_lark_wiki_settings_reject_non_wiki_url(project_root):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_WIKI_PARENT_URL=http://tenant.feishu.cn/docx/not-wiki\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="HTTPS /wiki"):
        load_project_settings(project_root, require_openai_key=False)


def test_lark_base_settings_reject_invalid_identity(project_root):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_BASE_TOKEN=base-token\n"
        "AUTO_NEWS_LARK_TABLE_ID=tbl_daily\n"
        "AUTO_NEWS_LARK_IDENTITY=auto\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="must be user or bot"):
        load_project_settings(project_root, require_openai_key=False)


def test_publish_thresholds_are_range_checked(project_root):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "AUTO_NEWS_MIN_SOURCE_SUCCESS_RATIO=1.1\n",
        encoding="utf-8",
    )

    with pytest.raises(ValidationError):
        load_project_settings(project_root)


def test_arxiv_ratio_is_range_checked(project_root):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "AUTO_NEWS_MAX_ARXIV_RATIO=-0.1\n",
        encoding="utf-8",
    )

    with pytest.raises(ValidationError):
        load_project_settings(project_root)


def test_reasoning_effort_is_range_checked(project_root):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "AUTO_NEWS_AGENT_REASONING_EFFORT=extreme\n",
        encoding="utf-8",
    )

    with pytest.raises(ValidationError):
        load_project_settings(project_root)


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits only")
def test_strict_env_permission_policy_rejects_exposed_secret(project_root):
    env_path = project_root / ".env"
    env_path.write_text(
        "OPENAI_API_KEY=project-key\n"
        "AUTO_NEWS_ENV_PERMISSION_POLICY=strict\n",
        encoding="utf-8",
    )
    env_path.chmod(0o644)

    with pytest.raises(ConfigError, match="chmod 600"):
        load_project_settings(project_root)
