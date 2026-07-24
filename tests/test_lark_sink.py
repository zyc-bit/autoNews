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
        summary="A concise frontier result summary.",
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
        "今日导读": (
            "**今日导读**\n\n"
            "今日导读内容\n\n"
            "**精选文章**\n\n"
            "**1. [Frontier result](https://example.org/result)**\n"
            "摘要：A concise frontier result summary."
        ),
        "文档链接": "https://tenant.feishu.cn/wiki/wik-child",
        "同步状态": "已同步",
    }
    write_argv = invocations[1]["argv"]
    assert write_argv[:3] == ["/opt/lark-cli", "base", "+record-upsert"]
    assert "--record-id" not in write_argv
    assert all(not directory.exists() for directory in temporary_directories)


def test_lark_brief_markdown_uses_ranked_top_five_and_localized_content():
    items = [
        CandidateItem(
            id=f"item-{index}",
            title=f"Article {index}",
            title_zh=f"精选文章 {index}" if index != 2 else None,
            summary=f"English summary {index}",
            summary_zh=(
                f"中文摘要 {index}\n包含多余空白" if index != 3 else None
            ),
            url=f"https://example.org/articles/{index}",
            source="Example",
            published_at=datetime(2026, 7, 10, index, tzinfo=UTC),
        )
        for index in range(1, 7)
    ]
    items[3].summary_zh = "长" * 200
    run = _sample_run().model_copy(update={"items": items})

    markdown = lark_sink._lark_brief_markdown(run)

    assert markdown.startswith(
        "**今日导读**\n\n今日导读内容\n\n**精选文章**\n\n"
    )
    assert "**1. [精选文章 1](https://example.org/articles/1)**" in markdown
    assert "**2. [Article 2](https://example.org/articles/2)**" in markdown
    assert "摘要：中文摘要 1 包含多余空白" in markdown
    assert "摘要：English summary 3" in markdown
    assert f"摘要：{'长' * 159}…" in markdown
    assert "长" * 160 not in markdown
    assert "**5. [精选文章 5](https://example.org/articles/5)**" in markdown
    assert "Article 6" not in markdown


def test_lark_brief_markdown_handles_blank_localization_and_unsafe_url():
    item = CandidateItem(
        id="item-edge",
        title="English [fallback]",
        title_zh="  ",
        summary="English fallback",
        summary_zh="\n ",
        url="https://example.org/a path/(draft)",
        source="Example",
        published_at=datetime(2026, 7, 10, 8, tzinfo=UTC),
    )
    run = _sample_run().model_copy(update={"items": [item]})

    markdown = lark_sink._lark_brief_markdown(run)

    assert (
        "[English \\[fallback\\]](https://example.org/a%20path/%28draft%29)"
        in markdown
    )
    assert "摘要：English fallback" in markdown


def test_lark_brief_markdown_handles_empty_run():
    run = _sample_run().model_copy(update={"items": [], "brief_zh": ""})

    assert lark_sink._lark_brief_markdown(run) == (
        "**今日导读**\n\n暂无导读。\n\n**精选文章**\n\n暂无精选文章。"
    )


def test_lark_brief_markdown_groups_ranked_items_by_focus_area():
    items = [
        CandidateItem(
            id="item-1",
            title="Agent platform",
            title_zh="智能体平台进展",
            url="https://example.org/agent",
            source="Example",
            topic_ids=["agi", "frontier_labs"],
            published_at=datetime(2026, 7, 10, 8, tzinfo=UTC),
        ),
        CandidateItem(
            id="item-2",
            title="Quantum result",
            title_zh="量子计算新结果",
            url="https://example.org/quantum",
            source="Example",
            topic_ids=["quantum_computing"],
            published_at=datetime(2026, 7, 10, 9, tzinfo=UTC),
        ),
        CandidateItem(
            id="item-3",
            title="Reasoning benchmark",
            title_zh="推理模型评测进展",
            url="https://example.org/reasoning",
            source="Example",
            topic_ids=["agi"],
            published_at=datetime(2026, 7, 10, 10, tzinfo=UTC),
        ),
        CandidateItem(
            id="item-4",
            title="Another agent result",
            title_zh="另一项智能体进展",
            url="https://example.org/agent-2",
            source="Example",
            topic_ids=["agi"],
            published_at=datetime(2026, 7, 10, 11, tzinfo=UTC),
        ),
    ]
    run = _sample_run().model_copy(update={"items": items})
    topic_names = {
        "agi": "AGI 与智能体",
        "earth_system_model": "地球系统模型（ESM）",
        "frontier_labs": "前沿实验室与产业",
        "quantum_computing": "量子计算",
    }

    markdown = lark_sink._lark_brief_markdown(run, topic_names)

    assert markdown.index("**今日导读**") < markdown.index("**关注领域速览**")
    assert markdown.index("**关注领域速览**") < markdown.index("**精选文章**")
    assert markdown.index("**AGI 与智能体｜3 条**") < markdown.index(
        "**地球系统模型（ESM）｜0 条**"
    )
    assert "• [#1 智能体平台进展](https://example.org/agent)" in markdown
    assert "• [#3 推理模型评测进展](https://example.org/reasoning)" in markdown
    assert "另有 1 条，详见完整报告。" in markdown
    assert "#4 另一项智能体进展" not in markdown.split(
        "**地球系统模型（ESM）｜0 条**", maxsplit=1
    )[0]
    assert "**地球系统模型（ESM）｜0 条**\n今日暂无入选信息。" in markdown
    assert "**前沿实验室与产业｜1 条**" in markdown
    assert "• [#1 智能体平台进展](https://example.org/agent)" in markdown
    assert "**量子计算｜1 条**" in markdown
    assert "• [#2 量子计算新结果](https://example.org/quantum)" in markdown


def test_lark_brief_markdown_uses_stored_topic_names_for_empty_areas():
    run = _sample_run().model_copy(
        update={
            "items": [],
            "topics": ["ai4s", "ai_hpc_convergence"],
            "metadata": {
                "topic_names": {
                    "ai4s": "AI for Science",
                    "ai_hpc_convergence": "AI 与 HPC 融合",
                }
            },
        }
    )

    markdown = lark_sink._lark_brief_markdown(run)

    assert "**AI for Science｜0 条**\n今日暂无入选信息。" in markdown
    assert "**AI 与 HPC 融合｜0 条**\n今日暂无入选信息。" in markdown
    assert markdown.endswith("**精选文章**\n\n暂无精选文章。")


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
