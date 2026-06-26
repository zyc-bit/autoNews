from __future__ import annotations

import os

import pytest

from autonews.exceptions import MissingAnthropicConfig
from autonews.settings import (
    build_claude_env,
    isolated_claude_environment,
    load_project_settings,
)


def test_project_env_overrides_shell(project_root, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "shell-key")
    (project_root / ".env").write_text(
        "ANTHROPIC_API_KEY=project-key\n"
        "ANTHROPIC_BASE_URL=https://gateway.example\n"
        "ANTHROPIC_MODEL=sonnet\n",
        encoding="utf-8",
    )

    settings = load_project_settings(project_root)

    assert settings.anthropic_api_key == "project-key"
    assert os.environ["ANTHROPIC_API_KEY"] == "project-key"
    env = build_claude_env(settings)
    assert env["ANTHROPIC_API_KEY"] == "project-key"
    assert env["ANTHROPIC_BASE_URL"] == "https://gateway.example"
    assert env["CLAUDE_CONFIG_DIR"].endswith(".runtime/claude-config")
    assert str(project_root) in env["CLAUDE_CONFIG_DIR"]


def test_missing_project_key_ignores_shell_credentials(project_root, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "shell-key")
    (project_root / ".env").write_text("ANTHROPIC_MODEL=sonnet\n", encoding="utf-8")

    with pytest.raises(MissingAnthropicConfig):
        load_project_settings(project_root)


def test_isolated_claude_environment_removes_inherited_auth(project_root, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "shell-token")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "oauth-token")
    (project_root / ".env").write_text(
        "ANTHROPIC_API_KEY=project-key\nANTHROPIC_MODEL=sonnet\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)

    with isolated_claude_environment(settings) as env:
        assert os.environ["ANTHROPIC_API_KEY"] == "project-key"
        assert "ANTHROPIC_AUTH_TOKEN" not in os.environ
        assert "CLAUDE_CODE_OAUTH_TOKEN" not in os.environ
        assert env["CLAUDE_CONFIG_DIR"].endswith(".runtime/claude-config")

    assert os.environ["ANTHROPIC_AUTH_TOKEN"] == "shell-token"
    assert os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth-token"
