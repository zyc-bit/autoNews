from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime

import pytest

from autonews.pipeline import storage
from autonews.core.models import CandidateItem, NewsRun, ScoreBreakdown


def _run(run_id: str, markdown: str) -> NewsRun:
    return NewsRun(
        id=run_id,
        generated_at=datetime(2026, 7, 10, 8, 0, tzinfo=UTC),
        since="24h",
        limit=10,
        markdown=markdown,
    )


def _item(item_id: str) -> CandidateItem:
    return CandidateItem(
        id=item_id,
        title=f"Item {item_id}",
        url=f"https://example.org/{item_id}",
        source="example",
        published_at=datetime(2026, 6, 1, tzinfo=UTC),
        score=ScoreBreakdown(total=0.5),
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


def test_same_run_can_record_generated_and_final_metadata_versions(tmp_path):
    generated = _run("run-1", "# Brief")
    storage.write_run_files(generated, tmp_path)

    completed = _run("run-1", "# Brief")
    completed.metadata["localdb"] = "synced"
    storage.write_run_files(completed, tmp_path)

    artifacts = tmp_path / "artifacts" / "2026-07-10"
    assert len(list(artifacts.glob("*.json"))) == 2
    assert storage.load_run_json(tmp_path, "2026-07-10").metadata["localdb"] == "synced"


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


async def test_cleanup_expired_storage_removes_payloads_keys_and_old_runs(tmp_path):
    db = tmp_path / "pipeline.sqlite3"
    await storage.save_items(
        db,
        [
            _item("old"),
            _item("protected"),
            _item("web-recent"),
            _item("edge"),
            _item("forced"),
        ],
    )
    old_run = _run("old-run", "# Old").model_copy(
        update={"generated_at": datetime(2026, 6, 28, 8, tzinfo=UTC)}
    )
    edge_run = _run("edge-run", "# Edge").model_copy(
        update={"generated_at": datetime(2026, 6, 29, 8, tzinfo=UTC)}
    )
    await storage.save_run(db, old_run)
    await storage.save_run(db, edge_run)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE items SET last_seen = '2026-06-28T08:00:00+00:00' "
            "WHERE id IN ('old', 'protected', 'web-recent')"
        )
        connection.execute(
            "UPDATE items SET last_seen = '2026-06-29T08:00:00+00:00' "
            "WHERE id = 'edge'"
        )
        connection.execute(
            "UPDATE items SET last_seen = '2026-07-20T08:00:00+00:00' "
            "WHERE id = 'forced'"
        )
        connection.commit()

    result = await storage.cleanup_expired_storage(
        db,
        cutoff_date=date(2026, 6, 29),
        protected_item_ids={"protected"},
        retained_item_ids={"web-recent"},
        forced_item_ids=("forced",),
    )

    assert result.deleted_item_ids == ("forced", "old")
    assert result.items_deleted == 2
    assert result.item_keys_deleted >= 2
    assert result.runs_deleted == 1
    with sqlite3.connect(db) as connection:
        item_ids = {
            row[0] for row in connection.execute("SELECT id FROM items ORDER BY id")
        }
        keyed_item_ids = {
            row[0] for row in connection.execute("SELECT DISTINCT item_id FROM item_keys")
        }
        run_ids = {row[0] for row in connection.execute("SELECT id FROM runs")}
    assert item_ids == {"edge", "protected", "web-recent"}
    assert "old" not in keyed_item_ids
    assert "forced" not in keyed_item_ids
    assert run_ids == {"edge-run"}

    again = await storage.cleanup_expired_storage(
        db,
        cutoff_date=date(2026, 6, 29),
        protected_item_ids={"protected"},
        retained_item_ids={"web-recent"},
    )
    assert again.items_deleted == 0
    assert again.item_keys_deleted == 0
    assert again.runs_deleted == 0


def test_cleanup_expired_report_files_removes_all_old_snapshot_versions(tmp_path):
    old = _run("old-1", "# Old one").model_copy(
        update={"generated_at": datetime(2026, 6, 28, 8, tzinfo=UTC)}
    )
    old_second = _run("old-2", "# Old two").model_copy(
        update={"generated_at": datetime(2026, 6, 28, 9, tzinfo=UTC)}
    )
    edge = _run("edge", "# Edge").model_copy(
        update={"generated_at": datetime(2026, 6, 29, 8, tzinfo=UTC)}
    )
    storage.write_run_files(old, tmp_path)
    storage.write_run_files(old_second, tmp_path)
    storage.write_run_files(edge, tmp_path)
    (tmp_path / "not-a-report.md").write_text("keep", encoding="utf-8")

    result = storage.cleanup_expired_report_files(
        tmp_path,
        cutoff_date=date(2026, 6, 29),
    )

    assert result.deleted_report_dates == ("2026-06-28",)
    assert result.files_deleted == 7
    assert not (tmp_path / "2026-06-28.md").exists()
    assert not (tmp_path / "data" / "2026-06-28.json").exists()
    assert not (tmp_path / "current" / "2026-06-28.json").exists()
    assert not (tmp_path / "artifacts" / "2026-06-28").exists()
    assert (tmp_path / "2026-06-29.md").exists()
    assert (tmp_path / "not-a-report.md").exists()

    again = storage.cleanup_expired_report_files(
        tmp_path,
        cutoff_date=date(2026, 6, 29),
    )
    assert again.deleted_report_dates == ()
    assert again.files_deleted == 0


def test_cleanup_report_files_rejects_external_or_symlinked_output_roots(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    old = _run("old", "# Old").model_copy(
        update={"generated_at": datetime(2026, 6, 28, 8, tzinfo=UTC)}
    )
    storage.write_run_files(old, outside)

    with pytest.raises(OSError, match="child of the project root"):
        storage.cleanup_expired_report_files(
            outside,
            cutoff_date=date(2026, 6, 29),
            project_root=project,
        )
    assert (outside / "2026-06-28.md").exists()

    linked = project / "reports"
    linked.symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError, match="symlinked report root"):
        storage.cleanup_expired_report_files(
            linked,
            cutoff_date=date(2026, 6, 29),
            project_root=project,
        )
    assert (outside / "2026-06-28.md").exists()

    nested_link = project / "safe-reports"
    nested_link.mkdir()
    (nested_link / "data").symlink_to(outside / "data", target_is_directory=True)
    with pytest.raises(OSError, match="symlinked report directory"):
        storage.validate_report_cleanup_root(
            nested_link,
            project_root=project,
        )

    with pytest.raises(OSError, match="must be a child"):
        storage.cleanup_expired_report_files(
            project,
            cutoff_date=date(2026, 6, 29),
            project_root=project,
        )
