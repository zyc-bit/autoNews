"""Idempotent publication of a completed news run into a Lark Wiki tree."""

from __future__ import annotations

import json
import os
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Mapping
from urllib.parse import urlsplit, urlunsplit

from autonews.exceptions import LarkWikiError
from autonews.lark_sink import (
    _LarkCommandFailure,
    _mapping_chain,
    _relative_at_path,
    _run_cli,
)
from autonews.models import NewsRun
from autonews.storage import report_date

_CREATE_RECOVERY_DELAYS = (0.0, 0.5, 1.0)
_NAVIGATION_XML = (
    '<hr/>'
    '<callout emoji="📝" background-color="light-blue" border-color="blue">'
    '<p>这里汇总 autoNews 每日自动生成的前沿信息报告。</p>'
    '</callout>'
    '<h2>每日更新导航</h2>'
    '<sub-page-list></sub-page-list>'
)


@dataclass(frozen=True, slots=True)
class LarkWikiSyncResult:
    """Outcome of publishing one dated report into the configured Wiki node."""

    action: Literal["created", "updated"]
    navigation_action: Literal["created", "existing"]
    node_token: str
    document_token: str
    url: str
    title: str
    report_date: str


@dataclass(frozen=True, slots=True)
class _WikiLocation:
    parent_url: str
    origin: str
    parent_token: str


@dataclass(frozen=True, slots=True)
class _WikiNode:
    space_id: str
    node_token: str
    document_token: str
    title: str
    obj_type: str
    node_type: str


def _parse_parent_url(value: str) -> _WikiLocation:
    parsed = urlsplit(value.strip())
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise LarkWikiError(
            "AUTO_NEWS_LARK_WIKI_PARENT_URL must be an HTTPS Wiki URL"
        )
    parts = [part for part in parsed.path.split("/") if part]
    try:
        wiki_index = parts.index("wiki")
        parent_token = parts[wiki_index + 1]
    except (ValueError, IndexError) as exc:
        raise LarkWikiError(
            "AUTO_NEWS_LARK_WIKI_PARENT_URL must contain /wiki/<node_token>"
        ) from exc
    if not parent_token:
        raise LarkWikiError("the configured Lark Wiki parent token is empty")
    origin = urlunsplit((parsed.scheme.lower(), parsed.netloc, "", "", ""))
    parent_url = f"{origin}/wiki/{parent_token}"
    return _WikiLocation(
        parent_url=parent_url,
        origin=origin,
        parent_token=parent_token,
    )


def _nested_mapping(payload: Any, key: str) -> Mapping[str, Any] | None:
    for mapping in _mapping_chain(payload):
        value = mapping.get(key)
        if isinstance(value, Mapping):
            return value
    return None


def _required_text(mapping: Mapping[str, Any], key: str, *, operation: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value:
        raise LarkWikiError(f"{operation} did not return {key}")
    return value


def _parse_node(value: Mapping[str, Any], *, operation: str) -> _WikiNode:
    return _WikiNode(
        space_id=_required_text(value, "space_id", operation=operation),
        node_token=_required_text(value, "node_token", operation=operation),
        document_token=_required_text(value, "obj_token", operation=operation),
        title=str(value.get("title") or ""),
        obj_type=_required_text(value, "obj_type", operation=operation),
        node_type=str(value.get("node_type") or "origin"),
    )


def _command(
    argv: list[str],
    *,
    project_root: Path,
    timeout: float,
    operation: str,
) -> Any:
    try:
        return _run_cli(
            argv,
            project_root=project_root,
            timeout=timeout,
            operation=operation,
            secrets=(),
        )
    except _LarkCommandFailure as exc:
        raise LarkWikiError(str(exc)) from exc


def _resolve_parent(
    *,
    executable: str,
    location: _WikiLocation,
    identity: str,
    project_root: Path,
    timeout: float,
) -> _WikiNode:
    payload = _command(
        [
            executable,
            "wiki",
            "spaces",
            "get_node",
            "--params",
            json.dumps({"token": location.parent_token}, separators=(",", ":")),
            "--format",
            "json",
            "--as",
            identity,
        ],
        project_root=project_root,
        timeout=timeout,
        operation="Lark Wiki parent lookup",
    )
    node_value = _nested_mapping(payload, "node")
    if node_value is None:
        raise LarkWikiError("Lark Wiki parent lookup did not return a node")
    node = _parse_node(node_value, operation="Lark Wiki parent lookup")
    if node.node_token != location.parent_token:
        raise LarkWikiError("Lark Wiki parent lookup returned a different node")
    if node.obj_type != "docx" or node.node_type != "origin":
        raise LarkWikiError("the configured Lark Wiki parent must be an origin docx node")
    return node


def _children_from_payload(payload: Any) -> tuple[list[Mapping[str, Any]], bool]:
    has_more = False
    for mapping in _mapping_chain(payload):
        has_more = has_more or bool(mapping.get("has_more", False))
        for key in ("nodes", "items"):
            values = mapping.get(key)
            if isinstance(values, list):
                if not all(isinstance(value, Mapping) for value in values):
                    raise LarkWikiError("Lark Wiki child list returned an invalid node")
                return list(values), has_more
    raise LarkWikiError("Lark Wiki child list did not return nodes")


def _list_children(
    *,
    executable: str,
    parent: _WikiNode,
    identity: str,
    project_root: Path,
    timeout: float,
) -> list[Mapping[str, Any]]:
    payload = _command(
        [
            executable,
            "wiki",
            "+node-list",
            "--space-id",
            parent.space_id,
            "--parent-node-token",
            parent.node_token,
            "--page-all",
            "--page-limit",
            "0",
            "--format",
            "json",
            "--as",
            identity,
        ],
        project_root=project_root,
        timeout=timeout,
        operation="Lark Wiki child lookup",
    )
    nodes, has_more = _children_from_payload(payload)
    if has_more:
        raise LarkWikiError(
            "Lark Wiki child lookup did not exhaust pagination; refusing to create"
        )
    return nodes


def _unique_child(
    nodes: list[Mapping[str, Any]],
    *,
    title: str,
    parent: _WikiNode,
) -> _WikiNode | None:
    matching = [node for node in nodes if node.get("title") == title]
    if len(matching) > 1:
        raise LarkWikiError(
            f"multiple Lark Wiki child documents use title {title!r}; "
            "refusing an ambiguous update"
        )
    if not matching:
        return None
    child = _parse_node(matching[0], operation="Lark Wiki child lookup")
    if child.space_id != parent.space_id:
        raise LarkWikiError("the matching Lark Wiki child belongs to another space")
    if child.obj_type != "docx" or child.node_type != "origin":
        raise LarkWikiError(
            f"the matching Lark Wiki child {title!r} is not an origin docx node"
        )
    return child


def _lookup_child(
    *,
    executable: str,
    parent: _WikiNode,
    title: str,
    identity: str,
    project_root: Path,
    timeout: float,
) -> _WikiNode | None:
    return _unique_child(
        _list_children(
            executable=executable,
            parent=parent,
            identity=identity,
            project_root=project_root,
            timeout=timeout,
        ),
        title=title,
        parent=parent,
    )


def _create_child(
    *,
    executable: str,
    parent: _WikiNode,
    title: str,
    identity: str,
    project_root: Path,
    timeout: float,
) -> _WikiNode:
    argv = [
        executable,
        "wiki",
        "nodes",
        "create",
        "--space-id",
        parent.space_id,
        "--data",
        json.dumps(
            {
                "node_type": "origin",
                "obj_type": "docx",
                "parent_node_token": parent.node_token,
                "title": title,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "--format",
        "json",
        "--as",
        identity,
    ]
    try:
        payload = _run_cli(
            argv,
            project_root=project_root,
            timeout=timeout,
            operation="Lark Wiki child creation",
            secrets=(),
        )
    except _LarkCommandFailure as create_error:
        # A request can reach Feishu but lose its response. Never retry create
        # blindly: resolve the deterministic title first to avoid duplicates.
        for delay in _CREATE_RECOVERY_DELAYS:
            if delay:
                time.sleep(delay)
            try:
                recovered = _lookup_child(
                    executable=executable,
                    parent=parent,
                    title=title,
                    identity=identity,
                    project_root=project_root,
                    timeout=timeout,
                )
            except LarkWikiError:
                continue
            if recovered is not None:
                return recovered
        raise LarkWikiError(str(create_error)) from create_error

    node_value = _nested_mapping(payload, "node")
    if node_value is None:
        raise LarkWikiError("Lark Wiki child creation did not return a node")
    child = _parse_node(node_value, operation="Lark Wiki child creation")
    if child.space_id != parent.space_id:
        raise LarkWikiError("Lark Wiki child creation returned the wrong space")
    if child.obj_type != "docx" or child.node_type != "origin":
        raise LarkWikiError("Lark Wiki child creation did not return an origin docx")
    return child


def _write_private_text(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)


def _document(payload: Any, *, operation: str) -> Mapping[str, Any]:
    value = _nested_mapping(payload, "document")
    if value is None:
        raise LarkWikiError(f"{operation} did not return a document")
    return value


def _ensure_update_success(payload: Any, *, operation: str) -> None:
    for mapping in _mapping_chain(payload):
        result = mapping.get("result")
        if isinstance(result, str):
            if result != "success":
                raise LarkWikiError(f"{operation} returned {result!r}")
            return
    raise LarkWikiError(f"{operation} did not return a result")


def _write_child_markdown(
    *,
    executable: str,
    child: _WikiNode,
    markdown_path: Path,
    identity: str,
    project_root: Path,
    timeout: float,
) -> None:
    payload = _command(
        [
            executable,
            "docs",
            "+update",
            "--api-version",
            "v2",
            "--doc",
            child.document_token,
            "--command",
            "overwrite",
            "--doc-format",
            "markdown",
            "--content",
            _relative_at_path(markdown_path, project_root),
            "--revision-id",
            "-1",
            "--format",
            "json",
            "--as",
            identity,
        ],
        project_root=project_root,
        timeout=timeout,
        operation="Lark Wiki child content write",
    )
    _ensure_update_success(payload, operation="Lark Wiki child content write")


def _fetch_parent_content(
    *,
    executable: str,
    parent: _WikiNode,
    identity: str,
    project_root: Path,
    timeout: float,
) -> str:
    payload = _command(
        [
            executable,
            "docs",
            "+fetch",
            "--api-version",
            "v2",
            "--doc",
            parent.document_token,
            "--doc-format",
            "xml",
            "--detail",
            "full",
            "--format",
            "json",
            "--as",
            identity,
        ],
        project_root=project_root,
        timeout=timeout,
        operation="Lark Wiki navigation read",
    )
    document = _document(payload, operation="Lark Wiki navigation read")
    content = document.get("content")
    if not isinstance(content, str):
        raise LarkWikiError("Lark Wiki navigation read did not return XML content")
    return content


def _has_sub_page_list(content: str) -> bool:
    try:
        root = ET.fromstring(f"<autonews-root>{content}</autonews-root>")
    except ET.ParseError as exc:
        raise LarkWikiError(f"could not parse Lark Wiki parent XML: {exc}") from exc
    return any(element.tag.rsplit("}", 1)[-1] == "sub-page-list" for element in root.iter())


def _ensure_navigation(
    *,
    executable: str,
    parent: _WikiNode,
    navigation_path: Path,
    identity: str,
    project_root: Path,
    timeout: float,
) -> Literal["created", "existing"]:
    if _has_sub_page_list(
        _fetch_parent_content(
            executable=executable,
            parent=parent,
            identity=identity,
            project_root=project_root,
            timeout=timeout,
        )
    ):
        return "existing"

    update_error: LarkWikiError | None = None
    try:
        payload = _command(
            [
                executable,
                "docs",
                "+update",
                "--api-version",
                "v2",
                "--doc",
                parent.document_token,
                "--command",
                "append",
                "--doc-format",
                "xml",
                "--content",
                _relative_at_path(navigation_path, project_root),
                "--revision-id",
                "-1",
                "--format",
                "json",
                "--as",
                identity,
            ],
            project_root=project_root,
            timeout=timeout,
            operation="Lark Wiki navigation write",
        )
        _ensure_update_success(payload, operation="Lark Wiki navigation write")
    except LarkWikiError as exc:
        update_error = exc

    # Verify the resulting document even when the response was lost. This makes
    # a timed-out but committed append safe to retry on the next scheduled run.
    verified = _has_sub_page_list(
        _fetch_parent_content(
            executable=executable,
            parent=parent,
            identity=identity,
            project_root=project_root,
            timeout=timeout,
        )
    )
    if verified:
        return "created"
    if update_error is not None:
        raise update_error
    raise LarkWikiError("Lark Wiki navigation write could not be verified")


def save_run_lark_wiki(
    run: NewsRun,
    *,
    cli_bin: str | os.PathLike[str],
    parent_url: str,
    identity: str,
    project_root: str | os.PathLike[str],
    timeout: float = 180,
) -> LarkWikiSyncResult:
    """Create/update the dated child document and ensure native title navigation."""

    if identity != "user":
        raise LarkWikiError("Lark Wiki publication requires user identity")
    if timeout <= 0:
        raise LarkWikiError("Lark Wiki timeout must be greater than zero")
    if not run.markdown.strip():
        raise LarkWikiError("cannot publish an empty Markdown report to Lark Wiki")

    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        raise LarkWikiError(f"project root is not a directory: {root}")
    location = _parse_parent_url(parent_url)
    executable = os.fspath(cli_bin)
    date = report_date(run)
    title = f"每日前沿速递 - {date}"

    parent = _resolve_parent(
        executable=executable,
        location=location,
        identity=identity,
        project_root=root,
        timeout=timeout,
    )
    child = _lookup_child(
        executable=executable,
        parent=parent,
        title=title,
        identity=identity,
        project_root=root,
        timeout=timeout,
    )
    action: Literal["created", "updated"] = "updated"
    if child is None:
        child = _create_child(
            executable=executable,
            parent=parent,
            title=title,
            identity=identity,
            project_root=root,
            timeout=timeout,
        )
        action = "created"

    with tempfile.TemporaryDirectory(
        prefix=".autonews-lark-wiki-", dir=root
    ) as temp_name:
        temp_dir = Path(temp_name).resolve()
        markdown_path = temp_dir / "report.md"
        navigation_path = temp_dir / "navigation.xml"
        _write_private_text(markdown_path, run.markdown)
        _write_private_text(navigation_path, _NAVIGATION_XML)
        _write_child_markdown(
            executable=executable,
            child=child,
            markdown_path=markdown_path,
            identity=identity,
            project_root=root,
            timeout=timeout,
        )
        navigation_action = _ensure_navigation(
            executable=executable,
            parent=parent,
            navigation_path=navigation_path,
            identity=identity,
            project_root=root,
            timeout=timeout,
        )

    return LarkWikiSyncResult(
        action=action,
        navigation_action=navigation_action,
        node_token=child.node_token,
        document_token=child.document_token,
        url=f"{location.origin}/wiki/{child.node_token}",
        title=title,
        report_date=date,
    )
