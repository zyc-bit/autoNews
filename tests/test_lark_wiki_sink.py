from __future__ import annotations

import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import autonews.lark_wiki_sink as wiki_sink
from autonews.exceptions import LarkWikiError
from autonews.lark_sink import _LarkCommandFailure
from autonews.lark_wiki_sink import save_run_lark_wiki
from autonews.models import NewsRun


PARENT_URL = "https://tenant.feishu.cn/wiki/wik_parent?from=copy"


def _sample_run() -> NewsRun:
    return NewsRun(
        id="run-20260710",
        generated_at=datetime(2026, 7, 10, 8, tzinfo=UTC),
        since="24h",
        limit=30,
        markdown="# 每日前沿速递 - 2026-07-10\n\n完整正文",
        brief_zh="今日导读",
    )


def _node(
    *,
    title: str,
    node_token: str,
    obj_token: str,
    parent_node_token: str = "wik_parent",
) -> dict[str, Any]:
    return {
        "space_id": "space-1",
        "node_token": node_token,
        "obj_token": obj_token,
        "obj_type": "docx",
        "node_type": "origin",
        "parent_node_token": parent_node_token,
        "title": title,
    }


def _parent_payload() -> dict[str, Any]:
    return {
        "ok": True,
        "data": {
            "node": _node(
                title="每日前沿信息挖掘",
                node_token="wik_parent",
                obj_token="doc_parent",
                parent_node_token="wik_root",
            )
        },
    }


def _read_at_file(argv: list[str], flag: str, root: Path) -> tuple[Path, str]:
    value = argv[argv.index(flag) + 1]
    assert value.startswith("@")
    relative = Path(value[1:])
    assert not relative.is_absolute()
    path = root / relative
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    return path, path.read_text(encoding="utf-8")


def test_save_run_lark_wiki_creates_child_writes_markdown_and_navigation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    calls: list[list[str]] = []
    temp_directories: list[Path] = []
    navigation_exists = False

    def fake_cli(argv: list[str], **kwargs: Any) -> Any:
        nonlocal navigation_exists
        calls.append(argv)
        assert kwargs["project_root"] == tmp_path.resolve()
        if argv[1:4] == ["wiki", "spaces", "get_node"]:
            return _parent_payload()
        if "+node-list" in argv:
            return {"ok": True, "data": {"nodes": [], "has_more": False}}
        if argv[1:4] == ["wiki", "nodes", "create"]:
            return {
                "ok": True,
                "data": {
                    "node": _node(
                        title="每日前沿速递 - 2026-07-10",
                        node_token="wik_child",
                        obj_token="doc_child",
                    )
                },
            }
        if "+update" in argv and argv[argv.index("--doc") + 1] == "doc_child":
            path, content = _read_at_file(argv, "--content", tmp_path)
            temp_directories.append(path.parent)
            assert content == _sample_run().markdown
            assert argv[argv.index("--doc-format") + 1] == "markdown"
            assert argv[argv.index("--command") + 1] == "overwrite"
            return {"ok": True, "data": {"result": "success"}}
        if "+fetch" in argv:
            content = (
                "<title>每日前沿信息挖掘</title>"
                + (
                    "<h2>每日更新导航</h2><sub-page-list></sub-page-list>"
                    if navigation_exists
                    else "<p></p>"
                )
            )
            return {
                "ok": True,
                "data": {"document": {"content": content, "revision_id": 5}},
            }
        if "+update" in argv and argv[argv.index("--doc") + 1] == "doc_parent":
            path, content = _read_at_file(argv, "--content", tmp_path)
            temp_directories.append(path.parent)
            assert "<h2>每日更新导航</h2>" in content
            assert "<sub-page-list></sub-page-list>" in content
            assert argv[argv.index("--doc-format") + 1] == "xml"
            assert argv[argv.index("--command") + 1] == "append"
            navigation_exists = True
            return {"ok": True, "data": {"result": "success"}}
        raise AssertionError(f"unexpected argv: {argv}")

    monkeypatch.setattr(wiki_sink, "_run_cli", fake_cli)

    result = save_run_lark_wiki(
        _sample_run(),
        cli_bin="/opt/lark-cli",
        parent_url=PARENT_URL,
        identity="user",
        project_root=tmp_path,
        timeout=17,
    )

    assert result.action == "created"
    assert result.navigation_action == "created"
    assert result.node_token == "wik_child"
    assert result.document_token == "doc_child"
    assert result.url == "https://tenant.feishu.cn/wiki/wik_child"
    assert result.title == "每日前沿速递 - 2026-07-10"
    assert result.report_date == "2026-07-10"
    create_argv = next(argv for argv in calls if argv[1:4] == ["wiki", "nodes", "create"])
    assert "--data" in create_argv
    assert all(not directory.exists() for directory in temp_directories)


def test_save_run_lark_wiki_reuses_child_and_existing_native_navigation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    create_called = False
    parent_update_called = False

    def fake_cli(argv: list[str], **_kwargs: Any) -> Any:
        nonlocal create_called, parent_update_called
        if argv[1:4] == ["wiki", "spaces", "get_node"]:
            return _parent_payload()
        if "+node-list" in argv:
            return {
                "ok": True,
                "data": {
                    "nodes": [
                        _node(
                            title="每日前沿速递 - 2026-07-10",
                            node_token="wik_existing",
                            obj_token="doc_existing",
                        )
                    ],
                    "has_more": False,
                },
            }
        if argv[1:4] == ["wiki", "nodes", "create"]:
            create_called = True
            raise AssertionError("existing child must not be recreated")
        if "+update" in argv and argv[argv.index("--doc") + 1] == "doc_existing":
            return {"ok": True, "data": {"result": "success"}}
        if "+fetch" in argv:
            return {
                "ok": True,
                "data": {
                    "document": {
                        "content": (
                            "<title>父文档</title>"
                            "<h2>每日更新导航</h2>"
                            "<sub-page-list id=\"nav\"></sub-page-list>"
                        )
                    }
                },
            }
        if "+update" in argv:
            parent_update_called = True
            raise AssertionError("existing navigation must not be recreated")
        raise AssertionError(f"unexpected argv: {argv}")

    monkeypatch.setattr(wiki_sink, "_run_cli", fake_cli)

    result = save_run_lark_wiki(
        _sample_run(),
        cli_bin="lark-cli",
        parent_url=PARENT_URL,
        identity="user",
        project_root=tmp_path,
    )

    assert result.action == "updated"
    assert result.navigation_action == "existing"
    assert result.node_token == "wik_existing"
    assert create_called is False
    assert parent_update_called is False


def test_save_run_lark_wiki_refuses_duplicate_daily_titles(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    writes = 0

    def fake_cli(argv: list[str], **_kwargs: Any) -> Any:
        nonlocal writes
        if argv[1:4] == ["wiki", "spaces", "get_node"]:
            return _parent_payload()
        if "+node-list" in argv:
            return {
                "ok": True,
                "data": {
                    "nodes": [
                        _node(
                            title="每日前沿速递 - 2026-07-10",
                            node_token=f"wik_{index}",
                            obj_token=f"doc_{index}",
                        )
                        for index in range(2)
                    ],
                    "has_more": False,
                },
            }
        writes += 1
        raise AssertionError("duplicate detection must happen before writes")

    monkeypatch.setattr(wiki_sink, "_run_cli", fake_cli)

    with pytest.raises(LarkWikiError, match="multiple Lark Wiki child"):
        save_run_lark_wiki(
            _sample_run(),
            cli_bin="lark-cli",
            parent_url=PARENT_URL,
            identity="user",
            project_root=tmp_path,
        )

    assert writes == 0


def test_save_run_lark_wiki_rejects_partial_child_write(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    parent_read = False

    def fake_cli(argv: list[str], **_kwargs: Any) -> Any:
        nonlocal parent_read
        if argv[1:4] == ["wiki", "spaces", "get_node"]:
            return _parent_payload()
        if "+node-list" in argv:
            return {
                "ok": True,
                "data": {
                    "nodes": [
                        _node(
                            title="每日前沿速递 - 2026-07-10",
                            node_token="wik_existing",
                            obj_token="doc_existing",
                        )
                    ],
                    "has_more": False,
                },
            }
        if "+update" in argv and argv[argv.index("--doc") + 1] == "doc_existing":
            return {"ok": True, "data": {"result": "partial_success"}}
        if "+fetch" in argv:
            parent_read = True
        raise AssertionError(f"unexpected argv: {argv}")

    monkeypatch.setattr(wiki_sink, "_run_cli", fake_cli)

    with pytest.raises(LarkWikiError, match="partial_success"):
        save_run_lark_wiki(
            _sample_run(),
            cli_bin="lark-cli",
            parent_url=PARENT_URL,
            identity="user",
            project_root=tmp_path,
        )

    assert parent_read is False


def test_save_run_lark_wiki_recovers_create_with_lost_response(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    list_calls = 0
    navigation_exists = True

    def fake_cli(argv: list[str], **_kwargs: Any) -> Any:
        nonlocal list_calls
        if argv[1:4] == ["wiki", "spaces", "get_node"]:
            return _parent_payload()
        if "+node-list" in argv:
            list_calls += 1
            nodes = []
            if list_calls >= 2:
                nodes = [
                    _node(
                        title="每日前沿速递 - 2026-07-10",
                        node_token="wik_recovered",
                        obj_token="doc_recovered",
                    )
                ]
            return {"ok": True, "data": {"nodes": nodes, "has_more": False}}
        if argv[1:4] == ["wiki", "nodes", "create"]:
            raise _LarkCommandFailure("creation response was lost")
        if "+update" in argv and argv[argv.index("--doc") + 1] == "doc_recovered":
            return {"ok": True, "data": {"result": "success"}}
        if "+fetch" in argv and navigation_exists:
            return {
                "ok": True,
                "data": {
                    "document": {
                        "content": "<title>父</title><sub-page-list></sub-page-list>"
                    }
                },
            }
        raise AssertionError(f"unexpected argv: {argv}")

    monkeypatch.setattr(wiki_sink, "_run_cli", fake_cli)
    monkeypatch.setattr(wiki_sink.time, "sleep", lambda _delay: None)

    result = save_run_lark_wiki(
        _sample_run(),
        cli_bin="lark-cli",
        parent_url=PARENT_URL,
        identity="user",
        project_root=tmp_path,
    )

    assert result.action == "created"
    assert result.node_token == "wik_recovered"
    assert list_calls == 2


@pytest.mark.parametrize(
    "parent_url,identity,error",
    [
        ("http://tenant.feishu.cn/wiki/wik_parent", "user", "HTTPS Wiki URL"),
        ("https://tenant.feishu.cn/docx/doc_parent", "user", "/wiki/<node_token>"),
        (PARENT_URL, "bot", "requires user identity"),
    ],
)
def test_save_run_lark_wiki_rejects_invalid_target_or_identity(
    tmp_path: Path,
    parent_url: str,
    identity: str,
    error: str,
):
    with pytest.raises(LarkWikiError, match=error):
        save_run_lark_wiki(
            _sample_run(),
            cli_bin="lark-cli",
            parent_url=parent_url,
            identity=identity,
            project_root=tmp_path,
        )
