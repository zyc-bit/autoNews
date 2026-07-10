from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import autonews.lark_sink as lark_sink
from autonews.exceptions import LarkBaseError
from autonews.models import CandidateItem, NewsRun
from autonews.lark_sink import save_run_lark


def _sample_run() -> NewsRun:
    item = CandidateItem(
        id="item-1",
        title="Frontier result",
        url="https://example.org/result",
        source="Example",
        published_at=datetime(2026, 7, 10, 8, tzinfo=UTC),
    )
    return NewsRun(
        id="run-20260710",
        # The report date remains UTC (and therefore July 10), while the Base
        # display timestamp is converted to July 11 in Asia/Singapore.
        generated_at=datetime(2026, 7, 10, 23, 30, 45, tzinfo=UTC),
        since="24h",
        limit=30,
        items=[item],
        markdown="# 每日前沿速递 - 2026-07-10\n\n正文",
        brief_zh="今日导读内容",
    )


def _completed(argv: list[str], payload: Any, *, returncode: int = 0):
    output = json.dumps(payload, ensure_ascii=False)
    if returncode:
        return subprocess.CompletedProcess(argv, returncode, stdout="", stderr=output)
    return subprocess.CompletedProcess(argv, returncode, stdout=output, stderr="")


def _read_at_argument(argv: list[str], flag: str, cwd: Path) -> tuple[Path, Any]:
    value = argv[argv.index(flag) + 1]
    assert value.startswith("@")
    assert not Path(value[1:]).is_absolute()
    path = cwd / value[1:]
    return path, json.loads(path.read_text(encoding="utf-8"))


def test_save_run_lark_creates_with_relative_files_and_proxy_free_argv(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    monkeypatch.setenv("HTTP_PROXY", "http://uppercase-proxy")
    monkeypatch.setenv("https_proxy", "http://lowercase-proxy")
    monkeypatch.setenv("AlL_PrOxY", "socks5://mixed-case-proxy")
    invocations: list[dict[str, Any]] = []
    temporary_directories: list[Path] = []

    def fake_run(argv: list[str], **kwargs: Any):
        assert isinstance(argv, list)
        cwd = Path(kwargs["cwd"])
        assert all(
            key.lower() not in {"http_proxy", "https_proxy", "all_proxy"}
            for key in kwargs["env"]
        )
        assert kwargs == {
            "cwd": tmp_path.resolve(),
            "env": kwargs["env"],
            "capture_output": True,
            "text": True,
            "timeout": 17,
            "check": False,
        }
        if "+record-list" in argv:
            path, body = _read_at_argument(argv, "--filter-json", cwd)
            temporary_directories.append(path.parent)
            invocations.append({"argv": argv, "filter": body})
            return _completed(
                argv,
                {
                    "code": 0,
                    "data": {
                        "data": [],
                        "record_id_list": [],
                        "fields": ["同步键"],
                        "field_id_list": ["fld-sync-key"],
                    },
                },
            )

        path, body = _read_at_argument(argv, "--json", cwd)
        temporary_directories.append(path.parent)
        invocations.append({"argv": argv, "fields": body})
        return _completed(argv, {"record": {"record_id": "rec-new"}, "created": True})

    monkeypatch.setattr(lark_sink.subprocess, "run", fake_run)

    result = save_run_lark(
        _sample_run(),
        cli_bin="/opt/lark-cli",
        base_token="base-secret-token",
        table_id="tbl-daily",
        document_url="https://tenant.feishu.cn/wiki/wik-child",
        identity="user",
        project_root=tmp_path,
        timeout=17,
    )

    assert result.action == "created"
    assert result.record_id == "rec-new"
    assert result.sync_key == "autonews:2026-07-10"
    assert result.report_date == "2026-07-10"
    assert invocations[0]["filter"] == {
        "logic": "and",
        "conditions": [["同步键", "==", "autonews:2026-07-10"]],
    }
    list_argv = invocations[0]["argv"]
    assert list_argv[:3] == ["/opt/lark-cli", "base", "+record-list"]
    assert list_argv[list_argv.index("--limit") + 1] == "2"
    assert list_argv[list_argv.index("--format") + 1] == "json"

    fields = invocations[1]["fields"]
    assert fields == {
        "文本": "每日前沿速递 2026-07-10",
        "同步键": "autonews:2026-07-10",
        "报告日期": "2026-07-10 00:00:00",
        "生成时间": "2026-07-11 07:30:45",
        "Run ID": "run-20260710",
        "条目数": 1,
        "今日导读": "今日导读内容",
        "文档链接": "https://tenant.feishu.cn/wiki/wik-child",
        "同步状态": "已同步",
    }
    write_argv = invocations[1]["argv"]
    assert write_argv[:3] == ["/opt/lark-cli", "base", "+record-upsert"]
    assert "--record-id" not in write_argv
    assert all(not directory.exists() for directory in temporary_directories)


def test_save_run_lark_parses_structured_projection_and_updates_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **kwargs: Any):
        calls.append(argv)
        if "+record-list" in argv:
            return _completed(
                argv,
                {
                    "code": 0,
                    "data": {
                        "data": [["autonews:2026-07-10"]],
                        "record_id_list": ["rec-existing"],
                        "fields": ["同步键"],
                        "field_id_list": ["fld-sync-key"],
                    },
                },
            )
        return _completed(
            argv,
            {"code": 0, "data": {"record": {"record_id": "rec-existing"}}},
        )

    monkeypatch.setattr(lark_sink.subprocess, "run", fake_run)

    result = save_run_lark(
        _sample_run(),
        cli_bin="lark-cli",
        base_token="base-token",
        table_id="tbl-daily",
        document_url="https://tenant.feishu.cn/wiki/wik-child",
        identity="user",
        project_root=tmp_path,
    )

    assert result.action == "updated"
    assert result.record_id == "rec-existing"
    write_argv = calls[1]
    index = write_argv.index("--record-id")
    assert write_argv[index + 1] == "rec-existing"


def test_save_run_lark_refuses_duplicate_sync_keys_and_cleans_temp_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    calls = 0
    temporary_directory: Path | None = None

    def fake_run(argv: list[str], **kwargs: Any):
        nonlocal calls, temporary_directory
        calls += 1
        path, _ = _read_at_argument(argv, "--filter-json", Path(kwargs["cwd"]))
        temporary_directory = path.parent
        return _completed(
            argv,
            {
                "data": {
                    "data": [["key"], ["key"]],
                    "record_id_list": ["rec-one", "rec-two"],
                }
            },
        )

    monkeypatch.setattr(lark_sink.subprocess, "run", fake_run)

    with pytest.raises(LarkBaseError, match="multiple Lark rows"):
        save_run_lark(
            _sample_run(),
            cli_bin="lark-cli",
            base_token="base-token",
            table_id="tbl-daily",
            document_url="https://tenant.feishu.cn/wiki/wik-child",
            identity="user",
            project_root=tmp_path,
        )

    assert calls == 1
    assert temporary_directory is not None
    assert not temporary_directory.exists()


def test_save_run_lark_resolves_created_record_when_write_omits_id(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    list_calls = 0
    write_calls = 0

    def fake_run(argv: list[str], **kwargs: Any):
        nonlocal list_calls, write_calls
        if "+record-list" in argv:
            list_calls += 1
            record_ids = [] if list_calls == 1 else ["rec-verified"]
            return _completed(
                argv,
                {"ok": True, "data": {"data": [], "record_id_list": record_ids}},
            )
        write_calls += 1
        return _completed(argv, {"ok": True, "data": {"created": True}})

    monkeypatch.setattr(lark_sink.subprocess, "run", fake_run)

    result = save_run_lark(
        _sample_run(),
        cli_bin="lark-cli",
        base_token="base-token",
        table_id="tbl-daily",
        document_url="https://tenant.feishu.cn/wiki/wik-child",
        identity="user",
        project_root=tmp_path,
    )

    assert result.action == "created"
    assert result.record_id == "rec-verified"
    assert list_calls == 2
    assert write_calls == 1


def test_save_run_lark_retries_structured_1254291_then_succeeds(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    write_calls = 0
    sleeps: list[float] = []

    def fake_run(argv: list[str], **kwargs: Any):
        nonlocal write_calls
        if "+record-list" in argv:
            return _completed(argv, {"data": {"data": [], "record_id_list": []}})
        write_calls += 1
        if write_calls < 3:
            return _completed(
                argv,
                {
                    "ok": False,
                    "error": {"code": 1254291, "message": "concurrent write conflict"},
                },
                returncode=1,
            )
        return _completed(argv, {"record": {"record_id": "rec-after-retry"}})

    monkeypatch.setattr(lark_sink.subprocess, "run", fake_run)
    monkeypatch.setattr(lark_sink.time, "sleep", sleeps.append)

    result = save_run_lark(
        _sample_run(),
        cli_bin="lark-cli",
        base_token="base-token",
        table_id="tbl-daily",
        document_url="https://tenant.feishu.cn/wiki/wik-child",
        identity="user",
        project_root=tmp_path,
    )

    assert result.record_id == "rec-after-retry"
    assert write_calls == 3
    assert sleeps == [0.5, 1.0]


def test_save_run_lark_stops_after_finite_1254291_retries(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    write_calls = 0

    def fake_run(argv: list[str], **kwargs: Any):
        nonlocal write_calls
        if "+record-list" in argv:
            return _completed(argv, {"data": {"data": [], "record_id_list": []}})
        write_calls += 1
        return _completed(
            argv,
            {"code": 1254291, "msg": "still conflicting"},
            returncode=1,
        )

    monkeypatch.setattr(lark_sink.subprocess, "run", fake_run)
    monkeypatch.setattr(lark_sink.time, "sleep", lambda _: None)

    with pytest.raises(LarkBaseError, match="still conflicting"):
        save_run_lark(
            _sample_run(),
            cli_bin="lark-cli",
            base_token="base-token",
            table_id="tbl-daily",
            document_url="https://tenant.feishu.cn/wiki/wik-child",
            identity="user",
            project_root=tmp_path,
        )

    assert write_calls == 3


@pytest.mark.parametrize(
    "document_url",
    [
        "",
        "http://tenant.feishu.cn/wiki/wik-child",
        "https://tenant.feishu.cn/docx/doc-child",
    ],
)
def test_save_run_lark_rejects_invalid_document_url_before_cli(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    document_url: str,
):
    def unexpected_run(*_args: Any, **_kwargs: Any):
        raise AssertionError("invalid document URL must fail before running lark-cli")

    monkeypatch.setattr(lark_sink.subprocess, "run", unexpected_run)

    with pytest.raises(LarkBaseError, match="HTTPS Wiki document URL"):
        save_run_lark(
            _sample_run(),
            cli_bin="lark-cli",
            base_token="base-token",
            table_id="tbl-daily",
            document_url=document_url,
            identity="user",
            project_root=tmp_path,
        )
