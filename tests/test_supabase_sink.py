from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from autonews.exceptions import SupabaseError
from autonews.models import CandidateItem, NewsRun, ScoreBreakdown
from autonews.storage import _supabase_run_row, save_run_supabase


def _sample_run(*, items: bool = True) -> NewsRun:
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
        score=ScoreBreakdown(relevance=0.9, total=0.94),
        reasons=["relevant"],
        key_points=["Measured result"],
        analysis_confidence="high",
    )
    return NewsRun(
        id="run-1",
        generated_at=datetime(2026, 6, 25, 12, 0, tzinfo=UTC),
        since="24h",
        limit=5,
        topics=["ai4s"],
        items=[item] if items else [],
        markdown="# Brief",
        brief_zh="今日导读",
    )


def test_supabase_run_row_excludes_local_sync_diagnostics():
    run = _sample_run()
    run.metadata.update(
        {
            "lark_base": "failed",
            "lark_base_action": "updated",
            "lark_base_error": "lark transport detail",
            "lark_base_record_id": "rec_internal",
            "supabase": "failed",
            "supabase_error": "internal transport detail",
            "records_collected": 12,
        }
    )

    row = _supabase_run_row(run)

    assert row["metadata"] == {"records_collected": 12}


@pytest.mark.asyncio
async def test_save_run_supabase_uses_one_atomic_rpc_request():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"report_date": "2026-06-25", "item_count": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await save_run_supabase(
            _sample_run(),
            base_url="https://demo.supabase.co/",
            service_role_key="service-key",
            client=client,
        )

    assert len(captured) == 1
    request = captured[0]
    assert request.method == "POST"
    assert request.url == httpx.URL(
        "https://demo.supabase.co/rest/v1/rpc/replace_daily_edition"
    )
    payload = json.loads(request.content)
    assert set(payload) == {"p_run", "p_items"}

    run_row = payload["p_run"]
    assert run_row["report_date"] == "2026-06-25"
    assert run_row["item_limit"] == 5  # NewsRun.limit -> item_limit
    assert run_row["summary_markdown"] == "# Brief"
    assert "brief_zh" not in run_row

    item_row = payload["p_items"][0]
    assert item_row["id"] == "item-1"
    assert item_row["report_date"] == "2026-06-25"
    assert item_row["rank"] == 0
    assert item_row["total_score"] == 0.94
    assert item_row["topic_ids"] == ["ai4s"]
    assert "key_points" not in item_row

    assert request.headers["apikey"] == "service-key"
    assert request.headers["authorization"] == "Bearer service-key"
    assert request.headers["content-type"] == "application/json"


@pytest.mark.asyncio
async def test_save_run_supabase_extended_payload_is_explicit():
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await save_run_supabase(
            _sample_run(),
            base_url="https://demo.supabase.co",
            service_role_key="service-key",
            client=client,
            extended=True,
        )

    assert captured[0]["p_run"]["brief_zh"] == "今日导读"
    assert captured[0]["p_items"][0]["key_points"] == ["Measured result"]
    assert captured[0]["p_items"][0]["analysis_confidence"] == "high"


@pytest.mark.asyncio
async def test_save_run_supabase_empty_edition_still_calls_replace_rpc():
    payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json={"item_count": 0})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await save_run_supabase(
            _sample_run(items=False),
            base_url="https://demo.supabase.co",
            service_role_key="k",
            client=client,
        )

    # An empty rerun must reach the RPC so it can delete prior edition membership.
    assert len(payloads) == 1
    assert payloads[0]["p_items"] == []


@pytest.mark.asyncio
async def test_save_run_supabase_raises_diagnostic_error_without_retrying():
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(409, text='{"message":"duplicate rank"}')

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SupabaseError) as error:
            await save_run_supabase(
                _sample_run(),
                base_url="https://demo.supabase.co",
                service_role_key="very-secret-token",
                client=client,
            )

    assert requests == 1
    assert "atomic edition replace failed (409)" in str(error.value)
    assert "duplicate rank" in str(error.value)
    assert "very-secret-token" not in str(error.value)
