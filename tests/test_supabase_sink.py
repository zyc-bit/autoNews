from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from autonews.exceptions import SupabaseError
from autonews.models import CandidateItem, NewsRun, ScoreBreakdown
from autonews.storage import save_run_supabase


def _sample_run() -> NewsRun:
    item = CandidateItem(
        id="item-1",
        title="Frontier result",
        summary="A summary.",
        url="https://example.org/a",
        source="arXiv",
        source_type="arxiv",
        published_at=datetime(2026, 6, 25, tzinfo=UTC),
        topic_ids=["ai4s"],
        evidence_urls=["https://example.org/a"],
        score=ScoreBreakdown(relevance=0.9, total=1.4),
        reasons=["relevant"],
    )
    return NewsRun(
        id="run-1",
        generated_at=datetime(2026, 6, 25, 12, 0, tzinfo=UTC),
        since="24h",
        limit=5,
        topics=["ai4s"],
        items=[item],
        markdown="# Brief",
    )


@pytest.mark.asyncio
async def test_save_run_supabase_upserts_runs_then_items():
    captured: list[tuple[str, list[dict], dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            (request.url.path, json.loads(request.content), dict(request.headers))
        )
        return httpx.Response(201)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await save_run_supabase(
        _sample_run(),
        base_url="https://demo.supabase.co",
        service_role_key="service-key",
        client=client,
    )
    await client.aclose()

    # runs must be written before items (foreign key ordering).
    assert [path for path, _, _ in captured] == ["/rest/v1/runs", "/rest/v1/items"]

    run_row = captured[0][1][0]
    assert run_row["report_date"] == "2026-06-25"
    assert run_row["item_limit"] == 5  # NewsRun.limit -> item_limit
    assert run_row["summary_markdown"] == "# Brief"
    assert "used_ai" not in run_row

    item_row = captured[1][1][0]
    assert item_row["id"] == "item-1"
    assert item_row["rank"] == 0
    assert item_row["total_score"] == 1.4
    assert item_row["topic_ids"] == ["ai4s"]

    headers = captured[0][2]
    assert headers["apikey"] == "service-key"
    assert headers["authorization"] == "Bearer service-key"
    assert "merge-duplicates" in headers["prefer"]


@pytest.mark.asyncio
async def test_save_run_supabase_raises_on_error_status():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(SupabaseError):
        await save_run_supabase(
            _sample_run(),
            base_url="https://demo.supabase.co",
            service_role_key="k",
            client=client,
        )
    await client.aclose()
