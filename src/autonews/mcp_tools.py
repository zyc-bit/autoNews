"""Claude Agent SDK in-process MCP tools for source access."""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx
import orjson
from claude_agent_sdk import create_sdk_mcp_server, tool

from autonews.fetchers import (
    fetch_rss_source,
    fetch_url_metadata,
    search_arxiv as fetch_arxiv,
    search_openalex as fetch_openalex,
    search_semantic_scholar as fetch_semantic_scholar,
)
from autonews.models import utc_now
from autonews.settings import AppSettings
from autonews.sources import RssSource
from autonews.storage import load_seen_keys
from autonews.topics import TopicsConfig


def _tool_text(payload: object) -> dict[str, list[dict[str, str]]]:
    text = orjson.dumps(payload, option=orjson.OPT_INDENT_2).decode("utf-8")
    return {"content": [{"type": "text", "text": text}]}


def _since_from_hours(hours: int | None) -> datetime:
    return utc_now() - timedelta(hours=hours or 24)


def create_autonews_mcp_server(settings: AppSettings, topics: TopicsConfig):
    topic_lookup = topics.by_id()

    @tool(
        "search_arxiv",
        "Search arXiv for frontier research candidates.",
        {"query": str, "topic_id": str, "max_results": int, "since_hours": int},
    )
    async def search_arxiv_tool(args):
        query = args.get("query") or args.get("topic_id") or ""
        topic = topic_lookup.get(args.get("topic_id", ""))
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            records = await fetch_arxiv(
                client,
                topic or query,
                since=_since_from_hours(args.get("since_hours")),
                limit=args.get("max_results") or 20,
            )
        return _tool_text([record.model_dump(mode="json") for record in records])

    @tool(
        "search_openalex",
        "Search OpenAlex for research candidates.",
        {"query": str, "topic_id": str, "max_results": int, "since_hours": int},
    )
    async def search_openalex_tool(args):
        query = args.get("query") or args.get("topic_id") or ""
        topic = topic_lookup.get(args.get("topic_id", ""))
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            records = await fetch_openalex(
                client,
                topic or query,
                since=_since_from_hours(args.get("since_hours")),
                limit=args.get("max_results") or 20,
            )
        return _tool_text([record.model_dump(mode="json") for record in records])

    @tool(
        "search_semantic_scholar",
        "Search Semantic Scholar for research candidates.",
        {"query": str, "topic_id": str, "max_results": int, "since_hours": int},
    )
    async def search_semantic_scholar_tool(args):
        query = args.get("query") or args.get("topic_id") or ""
        topic = topic_lookup.get(args.get("topic_id", ""))
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            records = await fetch_semantic_scholar(
                client,
                topic or query,
                since=_since_from_hours(args.get("since_hours")),
                limit=args.get("max_results") or 20,
            )
        return _tool_text([record.model_dump(mode="json") for record in records])

    @tool(
        "fetch_rss",
        "Fetch an RSS feed and return recent records.",
        {"url": str, "name": str, "source_type": str, "limit": int, "since_hours": int},
    )
    async def fetch_rss_tool(args):
        source = RssSource(
            name=args.get("name") or args.get("url") or "RSS",
            url=args["url"],
            source_type=args.get("source_type") or "rss",
        )
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            records = await fetch_rss_source(
                client,
                source,
                since=_since_from_hours(args.get("since_hours")),
                limit=args.get("limit") or 30,
            )
        return _tool_text([record.model_dump(mode="json") for record in records])

    @tool(
        "fetch_url_metadata",
        "Fetch page title and description metadata for a URL.",
        {"url": str},
    )
    async def fetch_url_metadata_tool(args):
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            metadata = await fetch_url_metadata(client, args["url"])
        return _tool_text(metadata)

    @tool(
        "load_seen_items",
        "Load recently seen dedupe keys from local autoNews history.",
        {"limit": int},
    )
    async def load_seen_items_tool(args):
        keys = sorted(await load_seen_keys(settings.database_path, limit=args.get("limit") or 5000))
        return _tool_text({"keys": keys})

    return create_sdk_mcp_server(
        name="autonews",
        version="0.1.0",
        tools=[
            search_arxiv_tool,
            search_openalex_tool,
            search_semantic_scholar_tool,
            fetch_rss_tool,
            fetch_url_metadata_tool,
            load_seen_items_tool,
        ],
    )


AUTONEWS_MCP_TOOL_NAMES = [
    "search_arxiv",
    "search_openalex",
    "search_semantic_scholar",
    "fetch_rss",
    "fetch_url_metadata",
    "load_seen_items",
]
