from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture()
def project_root(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "topics.yaml").write_text(
        """
topics:
  - id: ai4s
    name: AI for Science
    description: AI for science and discovery.
    keywords: ["AI for science", "protein design", "scientific discovery"]
    negative_keywords: ["course"]
    source_weights: {arxiv: 1.15, rss: 0.9}
    min_score: 0.4
  - id: agi
    name: AGI
    description: Agentic systems and reasoning.
    keywords: ["AGI", "autonomous agent", "reasoning model"]
    negative_keywords: ["marketing"]
    source_weights: {arxiv: 1.1, rss: 0.9}
    min_score: 0.4
""",
        encoding="utf-8",
    )
    (tmp_path / "config" / "sources.yaml").write_text(
        """
rss:
  - name: Example
    url: https://example.org/rss.xml
    source_type: rss
""",
        encoding="utf-8",
    )
    return tmp_path
