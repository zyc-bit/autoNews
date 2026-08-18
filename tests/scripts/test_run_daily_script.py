from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest


def _daily_wrapper(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "project"
    scripts = project / "scripts"
    binary_dir = project / ".venv" / "bin"
    scripts.mkdir(parents=True)
    binary_dir.mkdir(parents=True)
    source = Path(__file__).resolve().parents[2] / "scripts" / "run_daily.sh"
    wrapper = scripts / "run_daily.sh"
    shutil.copy2(source, wrapper)
    binary = binary_dir / "autonews"
    binary.write_text(
        """#!/usr/bin/env bash
echo "fake-autonews:$*"
if [ "${1:-}" = "cleanup" ]; then
  exit "${FAKE_CLEANUP_EXIT:-0}"
fi
exit "${FAKE_RUN_EXIT:-0}"
""",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    return wrapper, project


@pytest.mark.parametrize(
    ("run_exit", "cleanup_exit", "expected_exit"),
    [(7, 0, 7), (0, 8, 8), (7, 8, 7)],
)
def test_default_daily_wrapper_always_cleans_and_preserves_failure_status(
    tmp_path, run_exit, cleanup_exit, expected_exit
):
    wrapper, project = _daily_wrapper(tmp_path)
    environment = {
        **os.environ,
        "FAKE_RUN_EXIT": str(run_exit),
        "FAKE_CLEANUP_EXIT": str(cleanup_exit),
    }

    result = subprocess.run([wrapper], env=environment, check=False)

    assert result.returncode == expected_exit
    log = next((project / ".runtime" / "logs").glob("run-*.log")).read_text(
        encoding="utf-8"
    )
    assert "fake-autonews:run --since 24h --limit 30" in log
    assert "fake-autonews:cleanup --retention-days 30" in log


def test_explicit_daily_wrapper_command_does_not_add_cleanup(tmp_path):
    wrapper, project = _daily_wrapper(tmp_path)
    environment = {**os.environ, "FAKE_CLEANUP_EXIT": "9"}

    result = subprocess.run(
        [wrapper, "run", "--dry-run"],
        env=environment,
        check=False,
    )

    assert result.returncode == 0
    log = next((project / ".runtime" / "logs").glob("run-*.log")).read_text(
        encoding="utf-8"
    )
    assert "fake-autonews:run --dry-run" in log
    assert "fake-autonews:cleanup" not in log
