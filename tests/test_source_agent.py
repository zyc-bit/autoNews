from __future__ import annotations

import json

import httpx
import openai
import pytest

from autonews import localdb, source_agent
from autonews.settings import load_project_settings


def _settings(project_root, *, api_key: bool = True):
    lines = []
    if api_key:
        lines.append("OPENAI_API_KEY=test-key")
    lines.append("OPENAI_MODEL=test-model")
    (project_root / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return load_project_settings(project_root, require_openai_key=False)


class _FakeMessage:
    def __init__(self, content: str):
        self.content = content


class _FakeChoice:
    def __init__(self, content: str):
        self.message = _FakeMessage(content)


class _FakeCompletion:
    def __init__(self, content: str):
        self.choices = [_FakeChoice(content)]


def _mock_llm(monkeypatch, content: str, *, error: Exception | None = None) -> list:
    """把 openai.AsyncOpenAI 换成假实现，返回记录到的调用。"""

    calls = []

    class FakeCompletions:
        async def create(self, **kwargs):
            calls.append(("create", kwargs))
            if error is not None:
                raise error
            return _FakeCompletion(content)

    class FakeChat:
        completions = FakeCompletions()

    class FakeOpenAI:
        def __init__(self, **kwargs):
            calls.append(("init", kwargs))
            self.chat = FakeChat()

        async def close(self):
            return None

    monkeypatch.setattr(openai, "AsyncOpenAI", FakeOpenAI)
    return calls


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


def _mock_httpx(
    monkeypatch, *, response: _FakeResponse | None = None, error: Exception | None = None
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

        async def get(self, url):
            calls.append(("get", url))
            if error is not None:
                raise error
            return response or _FakeResponse()

    monkeypatch.setattr(source_agent.httpx, "AsyncClient", FakeClient)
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
    weights = await localdb.list_user_topic_weights(db, user["id"])
    # bogus_topic 被过滤，只有 ai4s 生效；三次 EMA 前推：1 - 0.8^3
    assert len(weights) == 1
    assert weights[0]["topic_id"] == "ai4s"
    assert weights[0]["weight"] == pytest.approx(0.488)
    assert weights[0]["n"] == 3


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
