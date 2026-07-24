from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from autonews import storage
from autonews.models import NewsRun


def _run(run_id: str, markdown: str) -> NewsRun:
    return NewsRun(
        id=run_id,
        generated_at=datetime(2026, 7, 10, 8, 0, tzinfo=UTC),
        since="24h",
        limit=10,
        markdown=markdown,
    )


def test_write_run_files_keeps_versions_and_moves_current_pointer(tmp_path):
    first = storage.write_run_files(_run("run-1", "# First"), tmp_path)
    second = storage.write_run_files(_run("run-2", "# Second"), tmp_path)

    artifacts = tmp_path / "artifacts" / "2026-07-10"
    assert len(list(artifacts.glob("*.md"))) == 2
    assert len(list(artifacts.glob("*.json"))) == 2
    assert (tmp_path / "2026-07-10.md").read_text(encoding="utf-8") == "# Second"
    assert storage.load_run_json(tmp_path, "2026-07-10").id == "run-2"

    pointer = json.loads((tmp_path / "current" / "2026-07-10.json").read_bytes())
    assert pointer["run_id"] == "run-2"
    assert pointer["json"].startswith("artifacts/2026-07-10/")
    assert first.paths is not None
    assert second.paths is not None
    assert first.paths.json == second.paths.json == str(tmp_path / "data" / "2026-07-10.json")


def test_pointer_is_committed_last_and_preserves_previous_complete_run(tmp_path, monkeypatch):
    storage.write_run_files(_run("run-1", "# First"), tmp_path)
    original_atomic_write = storage._atomic_write

    def fail_pointer(path, content):
        if path == tmp_path / "current" / "2026-07-10.json":
            raise OSError("simulated pointer failure")
        original_atomic_write(path, content)

    monkeypatch.setattr(storage, "_atomic_write", fail_pointer)
    with pytest.raises(OSError, match="pointer failure"):
        storage.write_run_files(_run("run-2", "# Second"), tmp_path)

    # Compatibility files may already be newer, but the authoritative pointer
    # still resolves to the prior complete artifact.
    assert storage.load_run_json(tmp_path, "2026-07-10").id == "run-1"


def test_same_run_can_record_generated_and_final_sync_status_versions(tmp_path):
    generated = _run("run-1", "# Brief")
    storage.write_run_files(generated, tmp_path)

    completed = _run("run-1", "# Brief")
    completed.metadata["lark_base"] = "synced"
    storage.write_run_files(completed, tmp_path)

    artifacts = tmp_path / "artifacts" / "2026-07-10"
    assert len(list(artifacts.glob("*.json"))) == 2
    assert storage.load_run_json(tmp_path, "2026-07-10").metadata["lark_base"] == "synced"


def test_atomic_write_removes_temporary_file_when_replace_fails(tmp_path, monkeypatch):
    destination = tmp_path / "report.json"

    def fail_replace(source, target):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(storage.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failure"):
        storage._atomic_write(destination, "complete payload")

    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


def test_load_run_json_rejects_pointer_outside_output_directory(tmp_path):
    current = tmp_path / "current"
    current.mkdir()
    (current / "2026-07-10.json").write_text(
        json.dumps({"json": "../elsewhere.json"}), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="escapes output directory"):
        storage.load_run_json(tmp_path, "2026-07-10")


def test_load_run_json_supports_legacy_data_file_without_pointer(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "2026-07-10.json").write_text(
        storage._json_dumps(_run("legacy-run", "# Legacy").model_dump(mode="json")),
        encoding="utf-8",
    )

    assert storage.load_run_json(tmp_path, "2026-07-10").id == "legacy-run"
