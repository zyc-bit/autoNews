from __future__ import annotations

import os

import pytest

from autonews.exceptions import MissingOpenAIConfig
from autonews.settings import (
    build_openai_env,
    isolated_openai_environment,
    load_project_settings,
)


def test_project_env_overrides_shell(project_root, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "shell-key")
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "OPENAI_BASE_URL=https://gateway.example/v1\n"
        "OPENAI_MODEL=gpt-5.5\n",
        encoding="utf-8",
    )

    settings = load_project_settings(project_root)

    assert settings.openai_api_key == "project-key"
    assert os.environ["OPENAI_API_KEY"] == "project-key"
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


def test_isolated_openai_environment_removes_inherited_auth(project_root, monkeypatch):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "OPENAI_BASE_URL=https://gateway.example/v1\n"
        "OPENAI_MODEL=gpt-5.5\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    monkeypatch.setenv("OPENAI_API_KEY", "shell-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://shell.example/v1")

    with isolated_openai_environment(settings) as env:
        assert os.environ["OPENAI_API_KEY"] == "project-key"
        assert os.environ["OPENAI_BASE_URL"] == "https://gateway.example/v1"
        assert env["OPENAI_MODEL"] == "gpt-5.5"

    assert os.environ["OPENAI_API_KEY"] == "shell-key"
    assert os.environ["OPENAI_BASE_URL"] == "https://shell.example/v1"
