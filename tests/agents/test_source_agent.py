from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import openai
import pytest

from autonews.db import localdb
from autonews.agents import source_agent
from autonews.pipeline.interests import normalize_interest_payload
from autonews.core.settings import load_project_settings


def _settings(project_root, *, api_key: bool = True):
    lines = []
    if api_key:
        lines.append("OPENAI_API_KEY=test-key")
    lines.append("OPENAI_MODEL=test-model")
    (project_root / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return load_project_settings(project_root, require_openai_key=False)


class _FakeLLMResponse:
    def __init__(self, content: str):
        self.output_text = content


def _mock_llm(monkeypatch, content: str, *, error: Exception | None = None) -> list:
    """把 openai.AsyncOpenAI 换成假实现，返回记录到的调用。"""

    calls = []

    class FakeResponses:
        async def create(self, **kwargs):
            calls.append(("create", kwargs))
            if error is not None:
                raise error
            return _FakeLLMResponse(content)

    class FakeOpenAI:
        def __init__(self, **kwargs):
            calls.append(("init", kwargs))
            self.responses = FakeResponses()

        async def close(self):
            return None

    monkeypatch.setattr(openai, "AsyncOpenAI", FakeOpenAI)
    return calls


async def test_call_llm_uses_responses_api(project_root, monkeypatch):
    settings = _settings(project_root)
    calls = _mock_llm(monkeypatch, '{"intent":"watch_topic"}')

    output = await source_agent._call_llm(
        settings,
        kind="topic",
        name="AI for Science",
        url=None,
        note="关注新论文",
    )

    assert output == '{"intent":"watch_topic"}'
    assert calls[1][0] == "create"
    assert calls[1][1]["model"] == "test-model"
    assert "AI for Science" in calls[1][1]["input"]
    assert calls[1][1]["max_output_tokens"] == source_agent.LLM_MAX_TOKENS
    assert "messages" not in calls[1][1]
    assert "max_tokens" not in calls[1][1]


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        content_type: str = "application/rss+xml",
        body: bytes = b"<rss><channel/></rss>",
    ):
        self.status_code = status_code
        self.headers = {"content-type": content_type}
        self.content = body
        self.text = body.decode("utf-8", errors="ignore")

    async def aclose(self):
        return None


def _mock_httpx(
    monkeypatch,
    *,
    response: _FakeResponse | None = None,
    responses: dict[str, _FakeResponse] | None = None,
    error: Exception | None = None,
) -> list:
    """把 source_agent 里的 httpx.AsyncClient 换成假实现，返回记录到的调用。"""

    calls = []

    class FakeClient:
        def __init__(self, **kwargs):
            calls.append(("init", kwargs))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, **_kwargs):
            calls.append(("get", url))
            if error is not None:
                raise error
            if responses is not None and url in responses:
                return responses[url]
            return response or _FakeResponse()

    monkeypatch.setattr(source_agent.httpx, "AsyncClient", FakeClient)

    async def get_test_url(client, url):
        return await client.get(url, follow_redirects=False)

    monkeypatch.setattr(source_agent, "get_public_http_url", get_test_url)
    return calls


def _llm_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)


async def test_site_with_reachable_url_resolves_and_stores_source(
    project_root, monkeypatch
):
    settings = _settings(project_root)
    _mock_llm(
        monkeypatch,
        _llm_json(
            {
                "intent": "add_source",
                "source": {
                    "name": "OpenAI 博客",
                    "url": "https://openai.com/blog/rss.xml",
                    "source_type": "rss",
                    "language": "en",
                },
                "topic_ids": [],
                "reply": "好的，这是一个很不错的源。",
            }
        ),
    )
    _mock_httpx(monkeypatch)
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "u1", token="t1")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="OpenAI Blog",
        url="https://openai.com/blog/rss.xml",
        note=None,
        duration="long",
    )

    assert row["status"] == "resolved"
    assert "下一次每日运行" in row["reply"]
    assert row["resolved_at"]
    resolution = row["resolution"]
    assert resolution["intent"] == "add_source"
    assert resolution["source"]["language"] == "en"

    sources = await localdb.list_user_sources(db, user["id"])
    assert len(sources) == 1
    source = sources[0]
    assert source["url"] == "https://openai.com/blog/rss.xml"
    assert source["name"] == "OpenAI 博客"
    assert source["source_type"] == "rss"
    assert source["language"] == "en"
    assert source["status"] == "active"
    assert source["expires_at"] is None
    assert source["request_id"] == row["id"]


async def test_temp_source_sets_expiry(project_root, monkeypatch):
    settings = _settings(project_root)
    _mock_llm(
        monkeypatch,
        _llm_json(
            {
                "intent": "add_source",
                "source": {
                    "name": "OpenAI Blog",
                    "url": "https://openai.com/blog/rss.xml",
                    "source_type": "rss",
                    "language": "en",
                },
                "topic_ids": [],
                "reply": "好的。",
            }
        ),
    )
    _mock_httpx(monkeypatch)
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "u1", token="t1")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="OpenAI Blog",
        url="https://openai.com/blog/rss.xml",
        note=None,
        duration="temp",
    )

    assert row["status"] == "resolved"
    assert "7 天" in row["reply"]
    sources = await localdb.list_user_sources(db, user["id"])
    assert len(sources) == 1
    assert sources[0]["expires_at"] is not None


async def test_wechat_without_url_stays_pending(project_root, monkeypatch):
    settings = _settings(project_root)
    _mock_llm(
        monkeypatch,
        _llm_json(
            {
                "intent": "add_source",
                "source": {
                    "name": "新智元",
                    "url": None,
                    "source_type": "wechat",
                    "language": "zh",
                },
                "topic_ids": [],
                "reply": "好的，已记录。",
            }
        ),
    )
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "u1", token="t1")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="wechat",
        name="新智元",
        url=None,
        note="想看新智元的推送",
        duration="long",
    )

    assert row["status"] == "pending"
    assert "桥接" in row["reply"]
    assert await localdb.list_user_sources(db, user["id"]) == []


async def test_conference_request_boosts_topic_weights(project_root, monkeypatch):
    settings = _settings(project_root)
    _mock_llm(
        monkeypatch,
        _llm_json(
            {
                "intent": "watch_topic",
                "source": None,
                "topic_ids": ["ai4s", "bogus_topic"],
                "reply": "好的。",
            }
        ),
    )
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "u1", token="t1")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="conference",
        name="NeurIPS",
        url=None,
        note="关注神经信息处理系统大会动态",
        duration="long",
    )

    assert row["status"] == "resolved"
    assert "AI for Science" in row["reply"]
    # 显式关注与点击/赞踩 EMA 分开，不污染长期行为画像。
    assert await localdb.list_user_topic_weights(db, user["id"]) == []

    # 旧版 watch_topic 仍兼容，但不再只是一次性 boost：同时建立持久检索。
    subscriptions = await localdb.list_user_interest_subscriptions(db, user["id"])
    assert len(subscriptions) == 1
    assert subscriptions[0]["kind"] == "conference"
    assert subscriptions[0]["query"]["venue"] == ["NeurIPS"]
    assert subscriptions[0]["topic_ids"] == ["ai4s"]
    assert "持续检索" in row["reply"]


async def test_missing_api_key_uses_fallback_without_llm(project_root, monkeypatch):
    settings = _settings(project_root, api_key=False)
    llm_calls = _mock_llm(monkeypatch, "should-not-be-used")
    _mock_httpx(monkeypatch)
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "u1", token="t1")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="OpenAI Blog",
        url="https://openai.com/blog/rss.xml",
        note=None,
        duration="long",
    )

    assert llm_calls == []  # 无 API key 时不实例化、不调用 LLM
    assert row["status"] == "resolved"
    assert "智能分析暂时不可用" in row["reply"]
    sources = await localdb.list_user_sources(db, user["id"])
    assert len(sources) == 1
    # 兜底默认 rss/zh
    assert sources[0]["source_type"] == "rss"
    assert sources[0]["language"] == "zh"


async def test_unreachable_url_stays_pending(project_root, monkeypatch):
    settings = _settings(project_root)
    _mock_llm(
        monkeypatch,
        _llm_json(
            {
                "intent": "add_source",
                "source": {
                    "name": "示例博客",
                    "url": "https://dead.example/rss.xml",
                    "source_type": "rss",
                    "language": "zh",
                },
                "topic_ids": [],
                "reply": "好的。",
            }
        ),
    )
    _mock_httpx(monkeypatch, error=httpx.ConnectError("connection refused"))
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "u1", token="t1")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="示例博客",
        url="https://dead.example/rss.xml",
        note=None,
        duration="long",
    )

    assert row["status"] == "pending"
    assert "无法访问" in row["reply"]
    assert await localdb.list_user_sources(db, user["id"]) == []


async def test_concrete_source_limit_rejects_before_network_access(project_root):
    settings = _settings(project_root, api_key=False)
    settings.personal_sources_per_user = 0
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "source-limit", token="t-source-limit")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="Extra blog",
        url="https://example.com/feed.xml",
        note=None,
        duration="long",
    )

    assert row["status"] == "rejected"
    assert "最多可保留 0 个" in row["reply"]
    assert await localdb.list_user_sources(db, user["id"]) == []


async def test_concrete_source_limit_rejects_expired_source_reactivation(
    project_root, monkeypatch
):
    settings = _settings(project_root, api_key=False)
    settings.personal_sources_per_user = 1
    _mock_httpx(monkeypatch)
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "source-revival", token="t-source-revival")

    expired = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="Temporary blog",
        url="https://temporary.example/feed.xml",
        note=None,
        duration="temp",
    )
    assert expired["status"] == "resolved"
    assert await localdb.mark_user_sources_expired(
        db, now_iso=(datetime.now(UTC) + timedelta(days=8)).isoformat()
    ) == 1

    current = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="Current blog",
        url="https://current.example/feed.xml",
        note=None,
        duration="long",
    )
    revival = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="Temporary blog",
        url="https://temporary.example/feed.xml",
        note=None,
        duration="long",
    )

    assert current["status"] == "resolved"
    assert revival["status"] == "rejected"
    assert "最多可保留 1 个" in revival["reply"]
    sources = await localdb.list_user_sources(db, user["id"])
    assert len(sources) == 2
    assert {row["status"] for row in sources} == {"active", "expired"}


async def test_non_json_llm_output_falls_back(project_root, monkeypatch):
    settings = _settings(project_root)
    _mock_llm(monkeypatch, "好的，我来帮你分析一下这个请求……")
    _mock_httpx(monkeypatch)
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "u1", token="t1")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="OpenAI Blog",
        url="https://openai.com/blog/rss.xml",
        note=None,
        duration="long",
    )

    # 非 JSON → 兜底：site+url 仍按 add_source 处理
    assert row["status"] == "resolved"
    assert "智能分析暂时不可用" in row["reply"]
    assert row["resolution"]["intent"] == "add_source"
    sources = await localdb.list_user_sources(db, user["id"])
    assert len(sources) == 1
    assert sources[0]["source_type"] == "rss"
    assert sources[0]["language"] == "zh"


async def test_watch_query_persists_structured_interest_for_new_user(
    project_root, monkeypatch
):
    settings = _settings(project_root)
    _mock_llm(
        monkeypatch,
        _llm_json(
            {
                "intent": "watch_query",
                "source": None,
                "topic_ids": ["agi"],
                "interest": {
                    "query": "具身智能产品动态",
                    "include_terms": ["embodied AI"],
                    "exclude_terms": ["融资"],
                    "entities": ["Figure AI"],
                    "aliases": {"Figure AI": ["Figure"]},
                    "topic_ids": ["agi"],
                    "content_types": ["产品"],
                    "language": "zh",
                    "academic": False,
                    "venue": [],
                    "year": None,
                },
                "reply": "已记录。",
            }
        ),
    )
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "new-interest-user", token="t-interest")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="other",
        name="具身智能产品",
        url=None,
        note="关注产品发布，但不要融资",
        duration="long",
    )

    assert row["status"] == "resolved"
    assert row["resolution"]["intent"] == "watch_query"
    subscriptions = await localdb.list_user_interest_subscriptions(db, user["id"])
    assert len(subscriptions) == 1
    subscription = subscriptions[0]
    assert subscription["query"]["query"] == "具身智能产品动态"
    assert subscription["query"]["exclude_terms"] == ["融资"]
    assert subscription["query"]["entities"] == ["Figure AI"]
    assert subscription["query"]["content_types"] == ["product"]
    assert subscription["query_hash"] == normalize_interest_payload(
        subscription["query"]
    ).query_hash


async def test_direction_without_api_key_builds_query_and_negative_terms(
    project_root, monkeypatch
):
    settings = _settings(project_root, api_key=False)
    llm_calls = _mock_llm(monkeypatch, "should-not-be-used")
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "fallback-interest", token="t-fallback")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="other",
        name="具身智能创业公司",
        url=None,
        note="关注产品发布，但不要融资新闻",
        duration="long",
    )

    assert llm_calls == []
    assert row["status"] == "resolved"
    assert row["resolution"]["intent"] == "watch_query"
    subscriptions = await localdb.list_user_interest_subscriptions(db, user["id"])
    assert len(subscriptions) == 1
    assert "具身智能创业公司" in subscriptions[0]["query"]["query"]
    assert subscriptions[0]["query"]["exclude_terms"] == ["融资新闻"]
    assert "持续检索" in row["reply"]


async def test_temp_watch_query_has_real_seven_day_expiry(project_root, monkeypatch):
    settings = _settings(project_root, api_key=False)
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "temp-interest", token="t-temp")
    before = datetime.now(UTC)

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="topic",
        name="AI Agent 产品发布",
        url=None,
        note=None,
        duration="temp",
    )

    subscription = (await localdb.list_user_interest_subscriptions(db, user["id"]))[0]
    expires_at = datetime.fromisoformat(subscription["expires_at"])
    assert row["status"] == "resolved"
    assert before + timedelta(days=6, hours=23) < expires_at
    assert expires_at < datetime.now(UTC) + timedelta(days=7, minutes=1)
    assert "7 天" in row["reply"]


async def test_saved_query_limit_rejects_new_distinct_subscription(project_root):
    settings = _settings(project_root, api_key=False)
    settings.personal_queries_per_user = 1
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "query-limit", token="t-query-limit")

    first = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="other",
        name="AI Agent 产品",
        url=None,
        note=None,
        duration="long",
    )
    second = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="other",
        name="量子计算产业",
        url=None,
        note=None,
        duration="long",
    )

    assert first["status"] == "resolved"
    assert second["status"] == "rejected"
    assert "最多可保留 1 条" in second["reply"]
    assert len(await localdb.list_user_interest_subscriptions(db, user["id"])) == 1


async def test_saved_query_limit_rejects_expired_same_hash_reactivation(project_root):
    settings = _settings(project_root, api_key=False)
    settings.personal_queries_per_user = 1
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "query-revival", token="t-query-revival")

    expired = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="other",
        name="AI Agent 产品",
        url=None,
        note=None,
        duration="temp",
    )
    assert expired["status"] == "resolved"
    assert await localdb.mark_user_interest_subscriptions_expired(
        db, now_iso=(datetime.now(UTC) + timedelta(days=8)).isoformat()
    ) == 1

    current = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="other",
        name="量子计算产业",
        url=None,
        note=None,
        duration="long",
    )
    revival = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="other",
        name="AI Agent 产品",
        url=None,
        note=None,
        duration="long",
    )

    assert current["status"] == "resolved"
    assert revival["status"] == "rejected"
    assert "最多可保留 1 条" in revival["reply"]
    subscriptions = await localdb.list_user_interest_subscriptions(db, user["id"])
    assert len(subscriptions) == 2
    assert {row["status"] for row in subscriptions} == {"active", "expired"}


async def test_html_site_discovers_and_validates_alternate_feed(
    project_root, monkeypatch
):
    settings = _settings(project_root, api_key=False)
    homepage = "https://example.com/news/"
    feed_url = "https://example.com/news/feed.xml"
    calls = _mock_httpx(
        monkeypatch,
        responses={
            homepage: _FakeResponse(
                content_type="text/html; charset=utf-8",
                body=(
                    b'<html><head><link rel="alternate" '
                    b'type="application/rss+xml" href="feed.xml"></head></html>'
                ),
            ),
            feed_url: _FakeResponse(
                content_type="application/rss+xml",
                body=b"<rss><channel><title>News</title></channel></rss>",
            ),
        },
    )
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "feed-discovery", token="t-feed")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="Example News",
        url=homepage,
        note=None,
        duration="long",
    )

    assert row["status"] == "resolved"
    assert ("get", homepage) in calls
    assert ("get", feed_url) in calls
    source = (await localdb.list_user_sources(db, user["id"]))[0]
    assert source["url"] == feed_url
    assert source["source_type"] == "rss"


async def test_html_without_feed_is_stored_as_html_news(project_root, monkeypatch):
    settings = _settings(project_root, api_key=False)
    _mock_httpx(
        monkeypatch,
        response=_FakeResponse(
            content_type="text/html",
            body=(
                b'<!doctype html><html><body><article><a href="/news/agent">'
                b'AI agent platform releases a major product update</a>'
                b'<time>2026-07-20</time></article></body></html>'
            ),
        ),
    )
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "html-news", token="t-html")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="No Feed News",
        url="https://example.com/news",
        note=None,
        duration="long",
    )

    assert row["status"] == "resolved"
    source = (await localdb.list_user_sources(db, user["id"]))[0]
    assert source["source_type"] == "html_news"


async def test_plain_or_javascript_homepage_is_not_marked_active(
    project_root, monkeypatch
):
    settings = _settings(project_root, api_key=False)
    _mock_httpx(
        monkeypatch,
        response=_FakeResponse(
            content_type="text/html",
            body=b"<!doctype html><html><body><div id='app'></div></body></html>",
        ),
    )
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "js-only", token="t-js-only")

    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="JS only site",
        url="https://example.com/app",
        note=None,
        duration="long",
    )

    assert row["status"] == "pending"
    assert await localdb.list_user_sources(db, user["id"]) == []


async def test_explicit_user_url_wins_over_llm_url(project_root, monkeypatch):
    settings = _settings(project_root)
    _mock_llm(
        monkeypatch,
        _llm_json(
            {
                "intent": "add_source",
                "source": {
                    "name": "模型识别名称",
                    "url": "https://hallucinated.example/feed.xml",
                    "source_type": "rss",
                    "language": "en",
                },
                "topic_ids": [],
                "reply": "好的。",
            }
        ),
    )
    calls = _mock_httpx(monkeypatch)
    db = project_root / "web.sqlite3"
    user = await localdb.create_user(db, "url-priority", token="t-url")

    explicit_url = "https://real.example/feed.xml"
    row = await source_agent.handle_source_request(
        settings,
        db,
        user_id=user["id"],
        kind="site",
        name="真实来源",
        url=explicit_url,
        note=None,
        duration="long",
    )

    assert row["status"] == "resolved"
    assert ("get", explicit_url) in calls
    assert all(call != ("get", "https://hallucinated.example/feed.xml") for call in calls)
    assert (await localdb.list_user_sources(db, user["id"]))[0]["url"] == explicit_url
