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
  - id: earth_system_model
    name: Earth System Models (ESM)
    description: Coupled models for Earth-system prediction and climate projection.
    keywords: ["Earth system model", "Earth system models", "coupled climate model", "CMIP"]
    keywords_zh: ["地球系统模型", "地球系统模式", "耦合气候模式"]
    negative_keywords: ["enterprise service management"]
    source_weights: {arxiv: 1.15, rss: 1.0}
    min_score: 0.4
  - id: ai_hpc_convergence
    name: AI-HPC Convergence
    description: AI and high-performance computing workflows.
    keywords: ["AI-HPC convergence", "AI for HPC", "AI-HPC workflows"]
    keywords_zh: ["AI 与 HPC 融合", "AI-HPC 工作流"]
    negative_keywords: ["consumer GPU"]
    source_weights: {arxiv: 1.1, rss: 0.95}
    min_score: 0.4
  - id: world_model
    name: World Models
    keywords: ["world model", "video world model"]
    keywords_zh: ["世界模型"]
    negative_keywords: ["Earth system model", "CMIP"]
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
