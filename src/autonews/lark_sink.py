"""Idempotent mirroring of a completed news run into a Lark Base table."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from autonews.exceptions import LarkBaseError
from autonews.models import CandidateItem, NewsRun
from autonews.storage import report_date

_PROXY_VARIABLES = {"http_proxy", "https_proxy", "all_proxy"}
_WRITE_RETRY_DELAYS = (0.5, 1.0)
_CONFLICT_CODE = 1254291
_FEATURED_ARTICLE_LIMIT = 5
_FEATURED_SUMMARY_LIMIT = 160
_TOPIC_ARTICLE_LIMIT = 2
_TOPIC_TITLE_LIMIT = 72


@dataclass(frozen=True, slots=True)
class LarkSyncResult:
    """Outcome of one idempotent Lark Base synchronization."""

    action: Literal["created", "updated"]
    record_id: str
    sync_key: str
    report_date: str


class _LarkCommandFailure(RuntimeError):
    def __init__(self, message: str, *, conflict: bool = False) -> None:
        super().__init__(message)
        self.conflict = conflict


def _proxy_free_environment() -> dict[str, str]:
    """Return the current environment without any case variant of proxy vars."""

    return {
        key: value
        for key, value in os.environ.items()
        if key.lower() not in _PROXY_VARIABLES
    }


def _try_json(value: str | None) -> Any | None:
    if not value or not value.strip():
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None


def _contains_error_code(value: Any, expected: int) -> bool:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key in {"code", "error_code", "errno"} and not isinstance(item, bool):
                if str(item) == str(expected):
                    return True
            if _contains_error_code(item, expected):
                return True
    elif isinstance(value, list):
        return any(_contains_error_code(item, expected) for item in value)
    return False


def _first_error_message(value: Any) -> str | None:
    if not isinstance(value, Mapping):
        return None
    for key in ("message", "msg", "hint"):
        message = value.get(key)
        if isinstance(message, str) and message.strip():
            return message.strip()
    error = value.get("error")
    if isinstance(error, Mapping):
        return _first_error_message(error)
    data = value.get("data")
    if isinstance(data, Mapping):
        return _first_error_message(data)
    return None


def _api_error_code(payload: Any) -> int | str | None:
    """Read a top-level API error code without mistaking record data for errors."""

    if not isinstance(payload, Mapping):
        return None
    code = payload.get("code")
    if code not in (None, 0, "0"):
        return code
    if payload.get("ok") is False:
        error = payload.get("error")
        if isinstance(error, Mapping):
            return error.get("code", "unknown")
        return "unknown"
    return None


def _redact(value: str, secrets: Sequence[str]) -> str:
    redacted = value
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "<redacted>")
    return redacted.strip()[:1000]


def _run_cli(
    argv: list[str],
    *,
    project_root: Path,
    timeout: float,
    operation: str,
    secrets: Sequence[str],
) -> Any:
    try:
        completed = subprocess.run(
            argv,
            cwd=project_root,
            env=_proxy_free_environment(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise _LarkCommandFailure(
            f"{operation} timed out after {timeout:g} seconds"
        ) from exc
    except OSError as exc:
        raise _LarkCommandFailure(f"could not run lark-cli for {operation}: {exc}") from exc

    stdout_payload = _try_json(completed.stdout)
    stderr_payload = _try_json(completed.stderr)
    payload = stdout_payload if stdout_payload is not None else stderr_payload
    conflict = any(
        _contains_error_code(candidate, _CONFLICT_CODE)
        for candidate in (stdout_payload, stderr_payload)
        if candidate is not None
    )

    if completed.returncode != 0:
        detail = _first_error_message(payload)
        if detail is None:
            detail = completed.stderr or completed.stdout or "no diagnostic output"
        raise _LarkCommandFailure(
            f"{operation} failed (exit {completed.returncode}): "
            f"{_redact(str(detail), secrets)}",
            conflict=conflict,
        )

    if stdout_payload is None:
        detail = _redact(completed.stdout or completed.stderr, secrets)
        raise _LarkCommandFailure(
            f"{operation} returned invalid JSON" + (f": {detail}" if detail else "")
        )

    error_code = _api_error_code(stdout_payload)
    if error_code is not None:
        detail = _first_error_message(stdout_payload) or "unknown API error"
        raise _LarkCommandFailure(
            f"{operation} failed (code {error_code}): {_redact(detail, secrets)}",
            conflict=_contains_error_code(stdout_payload, _CONFLICT_CODE),
        )
    return stdout_payload


def _mapping_chain(payload: Any) -> list[Mapping[str, Any]]:
    """Return nested API/shortcut envelopes connected through ``data`` keys."""

    mappings: list[Mapping[str, Any]] = []
    current = payload
    while isinstance(current, Mapping):
        mappings.append(current)
        child = current.get("data")
        if not isinstance(child, Mapping):
            break
        current = child
    return mappings


def _record_id_from_row(row: Any) -> str | None:
    if not isinstance(row, Mapping):
        return None
    for key in ("record_id", "id"):
        value = row.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _record_ids(payload: Any) -> tuple[list[str], bool]:
    """Parse both shortcut projections and raw Base API record-list envelopes."""

    mappings = _mapping_chain(payload)
    has_more = any(bool(mapping.get("has_more", False)) for mapping in mappings)
    for mapping in mappings:
        values = mapping.get("record_id_list")
        if isinstance(values, list):
            ids = [value for value in values if isinstance(value, str) and value]
            if len(ids) != len(values):
                raise LarkBaseError("Lark record-list returned invalid record_id_list")
            return ids, has_more

    for mapping in mappings:
        for key in ("items", "records", "data"):
            rows = mapping.get(key)
            if not isinstance(rows, list):
                continue
            ids = [_record_id_from_row(row) for row in rows]
            if all(record_id is not None for record_id in ids):
                return [record_id for record_id in ids if record_id], has_more
    raise LarkBaseError("Lark record-list JSON did not contain record identifiers")


def _written_record_id(payload: Any) -> str | None:
    for mapping in _mapping_chain(payload):
        direct = _record_id_from_row(mapping)
        if direct:
            return direct
        record = mapping.get("record")
        direct = _record_id_from_row(record)
        if direct:
            return direct
    return None


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    path.chmod(0o600)


def _relative_at_path(path: Path, project_root: Path) -> str:
    return "@" + path.relative_to(project_root).as_posix()


def _validate_document_url(value: str) -> str:
    if not isinstance(value, str):
        raise LarkBaseError(
            "Lark Base synchronization requires an HTTPS Wiki document URL"
        )
    normalized = value.strip()
    parsed = urlsplit(normalized)
    parts = [part for part in parsed.path.split("/") if part]
    if (
        parsed.scheme.lower() != "https"
        or not parsed.netloc
        or "wiki" not in parts
        or parts.index("wiki") == len(parts) - 1
    ):
        raise LarkBaseError(
            "Lark Base synchronization requires an HTTPS Wiki document URL"
        )
    return normalized


def _compact_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _short_summary(item: CandidateItem) -> str:
    preferred = (item.summary_zh or "").strip() or item.summary
    summary = _compact_text(preferred)
    if not summary:
        return "暂无摘要。"
    if len(summary) <= _FEATURED_SUMMARY_LIMIT:
        return summary
    return summary[: _FEATURED_SUMMARY_LIMIT - 1].rstrip() + "…"


def _markdown_title(value: str) -> str:
    """Escape the characters that can terminate a Markdown link label."""

    return (
        _compact_text(value)
        .replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _markdown_url(value: str) -> str:
    """Encode characters that can break a Markdown link destination."""

    return quote(value.strip(), safe=":/?#[]@!$&'*+,;=%")


def _preferred_title(item: CandidateItem) -> str:
    return _compact_text((item.title_zh or "").strip() or item.title) or "未命名文章"


def _short_title(item: CandidateItem) -> str:
    title = _preferred_title(item)
    if len(title) <= _TOPIC_TITLE_LIMIT:
        return title
    return title[: _TOPIC_TITLE_LIMIT - 1].rstrip() + "…"


def _topic_catalog(
    run: NewsRun, topic_names: Mapping[str, str] | None
) -> list[tuple[str, str]]:
    if topic_names:
        return [
            (str(topic_id), _compact_text(str(name)) or str(topic_id))
            for topic_id, name in topic_names.items()
        ]

    names: dict[str, str] = {}
    stored_names = run.metadata.get("topic_names")
    if isinstance(stored_names, Mapping):
        names.update(
            (str(topic_id), _compact_text(str(name)) or str(topic_id))
            for topic_id, name in stored_names.items()
        )

    ordered_ids: list[str] = []
    configured_ids = [topic_id for topic_id in run.topics if topic_id in names]
    for topic_id in [*configured_ids, *names]:
        if topic_id and topic_id not in ordered_ids:
            ordered_ids.append(topic_id)
    if run.topics and not names:
        ordered_ids.extend(dict.fromkeys(topic_id for topic_id in run.topics if topic_id))
    if not ordered_ids:
        for item in run.items:
            for topic_id in item.topic_ids:
                if topic_id and topic_id not in ordered_ids:
                    ordered_ids.append(topic_id)
    return [(topic_id, names.get(topic_id, topic_id)) for topic_id in ordered_ids]


def _topic_overview_lines(
    run: NewsRun, topic_names: Mapping[str, str] | None
) -> list[str]:
    catalog = _topic_catalog(run, topic_names)
    if not catalog:
        return []

    ranked_items = list(enumerate(run.items, start=1))
    lines = ["**关注领域速览**", ""]
    for topic_id, topic_name in catalog:
        matching = [
            (rank, item) for rank, item in ranked_items if topic_id in item.topic_ids
        ]
        lines.append(f"**{topic_name}｜{len(matching)} 条**")
        if not matching:
            lines.extend(["今日暂无入选信息。", ""])
            continue
        for rank, item in matching[:_TOPIC_ARTICLE_LIMIT]:
            title = _markdown_title(_short_title(item))
            lines.append(f"• [#{rank} {title}]({_markdown_url(item.url)})")
        remaining = len(matching) - _TOPIC_ARTICLE_LIMIT
        if remaining > 0:
            lines.append(f"另有 {remaining} 条，详见完整报告。")
        lines.append("")
    return lines


def _lark_brief_markdown(
    run: NewsRun, topic_names: Mapping[str, str] | None = None
) -> str:
    """Render the overview, focus-area pulse, and editor-ranked top articles."""

    lines = [
        "**今日导读**",
        "",
        run.brief_zh.strip() or "暂无导读。",
        "",
    ]
    lines.extend(_topic_overview_lines(run, topic_names))
    lines.extend(["**精选文章**", ""])
    featured_items = run.items[:_FEATURED_ARTICLE_LIMIT]
    if not featured_items:
        lines.append("暂无精选文章。")
    for index, item in enumerate(featured_items, start=1):
        title = _markdown_title(_preferred_title(item))
        lines.extend(
            [
                f"**{index}. [{title}]({_markdown_url(item.url)})**",
                f"摘要：{_short_summary(item)}",
                "",
            ]
        )
    return "\n".join(lines).rstrip()


def _lark_fields(
    run: NewsRun,
    *,
    document_url: str,
    topic_names: Mapping[str, str] | None = None,
    timezone_name: str,
) -> tuple[dict[str, object], str, str]:
    date = report_date(run)
    sync_key = f"autonews:{date}"
    document_url = _validate_document_url(document_url)
    generated_at = run.generated_at
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=UTC)
    generated_local = generated_at.astimezone(ZoneInfo(timezone_name))
    fields: dict[str, object] = {
        "文本": f"每日前沿速递 {date}",
        "同步键": sync_key,
        "报告日期": f"{date} 00:00:00",
        "生成时间": generated_local.strftime("%Y-%m-%d %H:%M:%S"),
        "Run ID": run.id,
        "条目数": len(run.items),
        "今日导读": _lark_brief_markdown(run, topic_names),
        "文档链接": document_url,
        "同步状态": "已同步",
    }
    return fields, sync_key, date


def save_run_lark(
    run: NewsRun,
    *,
    cli_bin: str | os.PathLike[str],
    base_token: str,
    table_id: str,
    document_url: str,
    identity: str,
    project_root: str | os.PathLike[str],
    topic_names: Mapping[str, str] | None = None,
    timezone_name: str = "Asia/Singapore",
    timeout: float = 300,
) -> LarkSyncResult:
    """Create or update the one Base row identified by this run's report date.

    The lark-cli process deliberately receives no HTTP(S)/ALL proxy variables.
    JSON arguments live in a private temporary directory under ``project_root``
    so the CLI receives only safe, relative ``@file`` paths.
    """

    if identity not in {"user", "bot"}:
        raise LarkBaseError("Lark identity must be 'user' or 'bot'")
    if timeout <= 0:
        raise LarkBaseError("Lark timeout must be greater than zero")
    if not base_token or not table_id:
        raise LarkBaseError("Lark base token and table ID are required")

    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise LarkBaseError(f"project root is not a directory: {root}")

    try:
        fields, sync_key, date = _lark_fields(
            run,
            document_url=document_url,
            topic_names=topic_names,
            timezone_name=timezone_name,
        )
    except (ValueError, OSError, ZoneInfoNotFoundError) as exc:
        raise LarkBaseError(f"invalid Lark timezone {timezone_name!r}: {exc}") from exc

    executable = os.fspath(cli_bin)
    common = [
        "--base-token",
        base_token,
        "--table-id",
        table_id,
    ]
    secrets = (base_token,)

    with tempfile.TemporaryDirectory(prefix=".autonews-lark-", dir=root) as temp_name:
        temp_dir = Path(temp_name).resolve()
        filter_path = temp_dir / "filter.json"
        fields_path = temp_dir / "fields.json"
        _write_json(
            filter_path,
            {"logic": "and", "conditions": [["同步键", "==", sync_key]]},
        )

        list_argv = [
            executable,
            "base",
            "+record-list",
            *common,
            "--filter-json",
            _relative_at_path(filter_path, root),
            "--field-id",
            "同步键",
            "--limit",
            "2",
            "--format",
            "json",
            "--as",
            identity,
        ]
        try:
            list_payload = _run_cli(
                list_argv,
                project_root=root,
                timeout=timeout,
                operation="Lark record lookup",
                secrets=secrets,
            )
        except _LarkCommandFailure as exc:
            raise LarkBaseError(str(exc)) from exc
        record_ids, has_more = _record_ids(list_payload)
        if has_more or len(record_ids) > 1:
            raise LarkBaseError(
                f"multiple Lark rows use synchronization key {sync_key!r}; "
                "refusing an ambiguous update"
            )

        _write_json(fields_path, fields)
        existing_record_id = record_ids[0] if record_ids else None
        write_argv = [
            executable,
            "base",
            "+record-upsert",
            *common,
        ]
        if existing_record_id:
            write_argv.extend(["--record-id", existing_record_id])
        write_argv.extend(
            [
                "--json",
                _relative_at_path(fields_path, root),
                "--format",
                "json",
                "--as",
                identity,
            ]
        )

        write_payload: Any | None = None
        attempts = len(_WRITE_RETRY_DELAYS) + 1
        for attempt in range(attempts):
            try:
                write_payload = _run_cli(
                    write_argv,
                    project_root=root,
                    timeout=timeout,
                    operation="Lark record write",
                    secrets=secrets,
                )
                break
            except _LarkCommandFailure as exc:
                if not exc.conflict or attempt == attempts - 1:
                    raise LarkBaseError(str(exc)) from exc
                time.sleep(_WRITE_RETRY_DELAYS[attempt])

        if write_payload is None:  # pragma: no cover - the loop always returns or raises
            raise LarkBaseError("Lark record write did not return a result")

        written_record_id = _written_record_id(write_payload) or existing_record_id
        if not written_record_id:
            # Some lark-cli versions report a successful create without returning
            # the new record ID. Resolve it from the same exact synchronization key
            # instead of retrying the create and risking a duplicate row.
            verification_delays = (0.0, 0.5, 1.0)
            for delay in verification_delays:
                if delay:
                    time.sleep(delay)
                try:
                    verification_payload = _run_cli(
                        list_argv,
                        project_root=root,
                        timeout=timeout,
                        operation="Lark record verification",
                        secrets=secrets,
                    )
                except _LarkCommandFailure as exc:
                    raise LarkBaseError(str(exc)) from exc
                verification_ids, verification_has_more = _record_ids(
                    verification_payload
                )
                if verification_has_more or len(verification_ids) > 1:
                    raise LarkBaseError(
                        f"multiple Lark rows use synchronization key {sync_key!r}; "
                        "refusing an ambiguous result"
                    )
                if verification_ids:
                    written_record_id = verification_ids[0]
                    break
        if not written_record_id:
            raise LarkBaseError(
                "Lark record write succeeded but the new record could not be resolved"
            )

        return LarkSyncResult(
            action="updated" if existing_record_id else "created",
            record_id=written_record_id,
            sync_key=sync_key,
            report_date=date,
        )
