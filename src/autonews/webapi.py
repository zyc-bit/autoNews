"""FastAPI backend for the intranet autoNews site.

Serves the JSON API consumed by the web frontend (same origin, so no CORS)
and hosts the static Next.js export from ``web/out``. Identity is nickname
only: a per-user opaque token rides in the ``autonews_token`` HttpOnly
cookie. All API payloads are camelCase; the frontend builds against the
field names below and they are part of the contract.
"""

from __future__ import annotations

import base64
import binascii
import logging
import time
from pathlib import Path
from typing import Any, Literal

import orjson
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from autonews import localdb, personalize, source_agent
from autonews.settings import AppSettings, load_project_settings

logger = logging.getLogger(__name__)

COOKIE_NAME = "autonews_token"
COOKIE_MAX_AGE_SECONDS = 90 * 24 * 3600
DEFAULT_PAGE_SIZE = 15
MAX_PAGE_SIZE = 50
RECENT_FEEDBACK_LIMIT = 20


# ---------------------------------------------------------------------------
# Request models (camelCase bodies)
# ---------------------------------------------------------------------------


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    nickname: str = Field(min_length=1, max_length=32)


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    item_id: str = Field(alias="itemId", min_length=1)
    signal: Literal["like", "dislike"]
    on: bool = True


class ClickRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    item_id: str = Field(alias="itemId", min_length=1)


class FavoriteRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    item_id: str = Field(alias="itemId", min_length=1)
    on: bool = True


class CommentRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    item_id: str = Field(alias="itemId", min_length=1)
    body: str = Field(min_length=1, max_length=1000)
    parent_id: int | None = Field(default=None, alias="parentId", ge=1)


class NotificationsReadRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    # 不传 / null 表示全部标已读
    ids: list[int] | None = None


class SourceRequestCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    kind: Literal["wechat", "site", "conference", "topic", "other"]
    name: str = Field(min_length=1, max_length=100)
    url: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=500)
    duration: Literal["long", "temp"] = "long"

    @field_validator("url")
    @classmethod
    def _url_must_be_http(cls, value: str | None) -> str | None:
        # url 非空时只接受 http(s) 链接；空串规整为 None
        if value is None or value == "":
            return None
        if not value.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        return value


# ---------------------------------------------------------------------------
# Response serializers (camelCase contract)
# ---------------------------------------------------------------------------


def _user_payload(user: dict[str, Any], stats: dict[str, int]) -> dict[str, Any]:
    return {
        "user": {
            "id": user["id"],
            "nickname": user["nickname"],
            "createdAt": user["created_at"],
        },
        "stats": {
            "feedbackCount": stats["feedback_count"],
            "favoriteCount": stats["favorite_count"],
        },
    }


def _signal_summary(item: dict[str, Any], stats: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "title": item["title"],
        "titleZh": item["title_zh"],
        "summaryZh": item["summary_zh"],
        "url": item["url"],
        "source": item["source"],
        "sourceType": item["source_type"],
        "publishedAt": item["published_at"],
        "category": item["category"],
        "topicIds": item["topic_ids"],
        "totalScore": item["total_score"],
        "rank": item.get("rank"),
        "reportDate": item.get("report_date"),
        "keyPoints": item["key_points"],
        "explore": bool(item["explore"]),
        "likeCount": stats["like_count"],
        "dislikeCount": stats["dislike_count"],
        "favoriteCount": stats["favorite_count"],
        "commentCount": stats["comment_count"],
        "myFeedback": stats["my_feedback"],
        "isFavorite": stats["is_favorite"],
        # 是否来自用户个人订阅源；全局条目没有该键，自然为 False
        "personal": bool(item.get("personal", False)),
    }


def _comment_payload(comment: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": comment["id"],
        "nickname": comment["nickname"],
        "body": comment["body"],
        "parentId": comment.get("parent_id"),
        "replyToNickname": comment.get("reply_to_nickname"),
        "createdAt": comment["created_at"],
    }


def _notification_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "type": row["type"],
        "itemId": row["item_id"],
        "itemTitle": row.get("item_title"),
        "fromNickname": row["actor_nickname"],
        "excerpt": row["excerpt"],
        "commentId": row["comment_id"],
        "createdAt": row["created_at"],
        "readAt": row["read_at"],
    }


def _source_request_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "name": row["name"],
        "url": row["url"],
        "note": row["note"],
        "duration": row["duration"],
        "status": row["status"],
        "reply": row["reply"],
        "createdAt": row["created_at"],
        "resolvedAt": row["resolved_at"],
    }


def _user_source_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "url": row["url"],
        "sourceType": row["source_type"],
        "language": row["language"],
        "status": row["status"],
        "expiresAt": row["expires_at"],
        "createdAt": row["created_at"],
    }


# ---------------------------------------------------------------------------
# Cursor codec (opaque base64 JSON)
# ---------------------------------------------------------------------------


def _encode_cursor(payload: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(orjson.dumps(payload)).decode("ascii").rstrip("=")


def _decode_cursor(raw: str) -> dict[str, Any]:
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = orjson.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="invalid cursor") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="invalid cursor")
    return payload


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------


def create_app(settings: AppSettings | None = None) -> FastAPI:
    settings = settings or load_project_settings(require_openai_key=False)
    app = FastAPI(title="autonews")
    app.state.settings = settings
    app.state.db_path = settings.local_web_db_path
    app.state.db_ready = False
    app.state.static_dir = settings.web_static_dir

    @app.middleware("http")
    async def access_log(request: Request, call_next: Any) -> Response:
        start = time.monotonic()
        response = await call_next(request)
        duration_ms = (time.monotonic() - start) * 1000
        logger.info(
            "%s %s -> %s (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response

    async def ensure_db() -> Path:
        if not app.state.db_ready:
            await localdb.init_web_db(app.state.db_path)
            app.state.db_ready = True
        return app.state.db_path

    async def current_user(request: Request) -> dict[str, Any] | None:
        token = request.cookies.get(COOKIE_NAME)
        if not token:
            return None
        db_path = await ensure_db()
        return await localdb.get_user_by_token(db_path, token)

    async def require_user(request: Request) -> dict[str, Any]:
        user = await current_user(request)
        if user is None:
            raise HTTPException(status_code=401, detail="unauthenticated")
        return user

    async def require_item(db_path: Path, item_id: str) -> dict[str, Any]:
        item = await localdb.get_item(db_path, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        return item

    # ------------------------------------------------------------------
    # Identity
    # ------------------------------------------------------------------

    @app.post("/api/users")
    async def create_or_login(payload: CreateUserRequest, response: Response) -> dict:
        """Register on first use; the same nickname always logs back in."""

        db_path = await ensure_db()
        user = await localdb.get_user_by_nickname(db_path, payload.nickname)
        if user is None:
            user = await localdb.create_user(
                db_path, payload.nickname, token=localdb.new_user_token()
            )
        response.set_cookie(
            COOKIE_NAME,
            user["token"],
            max_age=COOKIE_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
            path="/",
        )
        stats = await localdb.user_stats(db_path, user["id"])
        return _user_payload(user, stats)

    @app.get("/api/me")
    async def me(request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        stats = await localdb.user_stats(db_path, user["id"])
        return _user_payload(user, stats)

    # ------------------------------------------------------------------
    # Brief & signals
    # ------------------------------------------------------------------

    @app.get("/api/brief/latest")
    async def latest_brief() -> dict:
        db_path = await ensure_db()
        run = await localdb.get_latest_run(db_path)
        if run is None:
            raise HTTPException(status_code=404, detail="no brief available")
        metadata = run["metadata"]
        brief_zh = (
            (run.get("brief_zh") or "").strip()
            or str(metadata.get("brief_zh") or "").strip()
            or None
        )
        return {
            "reportDate": run["report_date"],
            "runId": run["run_id"],
            "generatedAt": run["generated_at"],
            "briefZh": brief_zh,
            "summaryMarkdown": run["summary_markdown"],
            "metadata": metadata,
        }

    async def _global_page(
        db_path: Path, decoded: dict[str, Any] | None, limit: int
    ) -> tuple[list[dict[str, Any]], str | None]:
        after = None
        if decoded is not None:
            key = decoded.get("g")
            if not (isinstance(key, list) and len(key) == 3):
                raise HTTPException(status_code=400, detail="invalid cursor")
            after = (str(key[0]), int(key[1]), str(key[2]))
        rows = await localdb.list_edition_page(db_path, after=after, limit=limit + 1)
        page = rows[:limit]
        next_cursor = None
        if len(rows) > limit and page:
            last = page[-1]
            next_cursor = _encode_cursor(
                {"g": [last["report_date"], last["rank"], last["id"]]}
            )
        return page, next_cursor

    async def _personal_page(
        db_path: Path, user: dict[str, Any], decoded: dict[str, Any] | None, limit: int
    ) -> tuple[list[dict[str, Any]], str | None]:
        # 个人排序只重排最新一版日报；翻完之后按全局序继续更早的版本。
        if decoded is not None and "g" in decoded:
            return await _global_page(db_path, decoded, limit)
        offset = 0
        if decoded is not None:
            position = decoded.get("p")
            if not isinstance(position, int) or position < 0:
                raise HTTPException(status_code=400, detail="invalid cursor")
            offset = position
        report_date, items = await localdb.list_latest_edition_items(db_path)
        if report_date is None:
            return [], None
        # 合并该用户当日个人订阅源产出的条目：已存在于全局列表的只打标，否则追加
        for item in items:
            item["personal"] = False
        by_id = {item["id"]: item for item in items}
        for item in await localdb.list_user_edition_items(
            db_path, report_date, user["id"]
        ):
            existing = by_id.get(item["id"])
            if existing is not None:
                existing["personal"] = True
            else:
                item["personal"] = True
                by_id[item["id"]] = item
                items.append(item)
        combined = items
        weights = {
            row["topic_id"]: row["weight"]
            for row in await localdb.list_user_topic_weights(db_path, user["id"])
        }
        n_user = await localdb.count_user_feedback(db_path, user["id"])
        ranked = personalize.rank_items_for_user(combined, weights, n_user)
        page = ranked[offset : offset + limit]
        next_cursor = None
        if offset + limit < len(ranked):
            next_cursor = _encode_cursor({"p": offset + limit})
        elif page:
            next_cursor = _encode_cursor({"g": [report_date, 2**31 - 1, ""]})
        return page, next_cursor

    @app.get("/api/signals")
    async def list_signals(
        request: Request,
        cursor: str | None = Query(default=None),
        sort: Literal["global", "personal"] = Query(default="global"),
        limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    ) -> dict:
        db_path = await ensure_db()
        user = await current_user(request)
        decoded = _decode_cursor(cursor) if cursor else None
        if sort == "personal" and user is None:
            # 未认证时静默回退全局排序。
            sort = "global"
        if sort == "personal":
            page, next_cursor = await _personal_page(db_path, user, decoded, limit)
        else:
            page, next_cursor = await _global_page(db_path, decoded, limit)
        stats = await localdb.item_stats(
            db_path,
            [item["id"] for item in page],
            user_id=user["id"] if user else None,
        )
        return {
            "items": [_signal_summary(item, stats[item["id"]]) for item in page],
            "nextCursor": next_cursor,
        }

    @app.get("/api/signals/{item_id}")
    async def signal_detail(item_id: str, request: Request) -> dict:
        db_path = await ensure_db()
        item = await require_item(db_path, item_id)
        user = await current_user(request)
        membership = await localdb.get_latest_edition_membership(db_path, item_id)
        item["report_date"] = membership["report_date"] if membership else None
        item["rank"] = membership["rank"] if membership else None
        stats = (
            await localdb.item_stats(
                db_path, [item_id], user_id=user["id"] if user else None
            )
        )[item_id]
        comments = await localdb.list_comments(db_path, item_id)
        payload = _signal_summary(item, stats)
        payload.update(
            {
                "bodyZh": item["body_zh"],
                "authors": item["authors"],
                "doi": item["doi"],
                "arxivId": item["arxiv_id"],
                "evidenceUrls": item["evidence_urls"],
                "reasons": item["reasons"],
                "riskFlags": item["risk_flags"],
                "analysisConfidence": item["analysis_confidence"],
                "score": item["score"],
                "comments": [_comment_payload(comment) for comment in comments],
            }
        )
        return payload

    # ------------------------------------------------------------------
    # Feedback / click / favorites / comments
    # ------------------------------------------------------------------

    @app.post("/api/feedback")
    async def submit_feedback(payload: FeedbackRequest, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        await require_item(db_path, payload.item_id)
        if payload.on:
            # like/dislike 互斥：先撤掉反向信号（含画像回滚）再写入新信号。
            opposite = "dislike" if payload.signal == "like" else "like"
            if await localdb.remove_feedback(
                db_path, user["id"], payload.item_id, opposite
            ):
                await personalize.apply_feedback(
                    db_path, user["id"], payload.item_id, opposite, on=False
                )
            if await localdb.add_feedback(
                db_path, user["id"], payload.item_id, payload.signal
            ):
                await personalize.apply_feedback(
                    db_path, user["id"], payload.item_id, payload.signal, on=True
                )
        elif await localdb.remove_feedback(
            db_path, user["id"], payload.item_id, payload.signal
        ):
            await personalize.apply_feedback(
                db_path, user["id"], payload.item_id, payload.signal, on=False
            )
        my_feedback = await localdb.list_user_item_feedback(
            db_path, user["id"], payload.item_id
        )
        return {"ok": True, "myFeedback": my_feedback}

    @app.post("/api/click")
    async def submit_click(payload: ClickRequest, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        await require_item(db_path, payload.item_id)
        # click 是弱信号，同一用户同一条目只计一次（UNIQUE 幂等）。
        if await localdb.add_feedback(db_path, user["id"], payload.item_id, "click"):
            await personalize.apply_feedback(
                db_path, user["id"], payload.item_id, "click", on=True
            )
        return {"ok": True}

    @app.get("/api/favorites")
    async def list_favorites(request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        items = await localdb.list_favorite_items(db_path, user["id"])
        stats = await localdb.item_stats(
            db_path, [item["id"] for item in items], user_id=user["id"]
        )
        return {
            "items": [_signal_summary(item, stats[item["id"]]) for item in items]
        }

    @app.post("/api/favorites")
    async def set_favorite(payload: FavoriteRequest, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        await require_item(db_path, payload.item_id)
        is_favorite = await localdb.set_favorite(
            db_path, user["id"], payload.item_id, on=payload.on
        )
        return {"ok": True, "isFavorite": is_favorite}

    @app.get("/api/comments")
    async def list_item_comments(
        item_id: str = Query(alias="itemId", min_length=1),
    ) -> dict:
        db_path = await ensure_db()
        comments = await localdb.list_comments(db_path, item_id)
        return {"comments": [_comment_payload(comment) for comment in comments]}

    @app.post("/api/comments")
    async def create_comment(payload: CommentRequest, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        await require_item(db_path, payload.item_id)
        parent = None
        if payload.parent_id is not None:
            parent = await localdb.get_comment(db_path, payload.parent_id)
            if parent is None or parent["item_id"] != payload.item_id:
                raise HTTPException(status_code=400, detail="invalid parent comment")
        comment = await localdb.add_comment(
            db_path, user["id"], payload.item_id, payload.body, parent_id=payload.parent_id
        )
        if parent is not None and parent["user_id"] != user["id"]:
            # A 回复 B（A≠B）时给 B 发一条回复通知；excerpt 截取回复正文开头
            await localdb.add_notification(
                db_path,
                parent["user_id"],
                type="comment_reply",
                item_id=payload.item_id,
                comment_id=comment["id"],
                actor_nickname=user["nickname"],
                excerpt=comment["body"][:120],
            )
        comment["nickname"] = user["nickname"]
        comment["reply_to_nickname"] = parent["nickname"] if parent else None
        return {"comment": _comment_payload(comment)}

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------

    @app.get("/api/notifications")
    async def list_my_notifications(request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        rows, unread = await localdb.list_notifications(db_path, user["id"], limit=50)
        return {
            "notifications": [_notification_payload(row) for row in rows],
            "unreadCount": unread,
        }

    @app.post("/api/notifications/read")
    async def mark_notifications_read(
        payload: NotificationsReadRequest, request: Request
    ) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        await localdb.mark_notifications_read(db_path, user["id"], payload.ids)
        return {"ok": True}

    # ------------------------------------------------------------------
    # Personal profile
    # ------------------------------------------------------------------

    @app.get("/api/profile/me")
    async def profile_me(request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        stats = await localdb.user_stats(db_path, user["id"])
        weights = await localdb.list_user_topic_weights(db_path, user["id"])
        recent = await localdb.list_recent_feedback(
            db_path, user["id"], limit=RECENT_FEEDBACK_LIMIT
        )
        return {
            "nickname": user["nickname"],
            "profileText": user.get("profile_text"),
            "topicWeights": [
                {"topicId": row["topic_id"], "weight": row["weight"], "n": row["n"]}
                for row in weights
            ],
            "stats": {
                "feedbackCount": stats["feedback_count"],
                "likeCount": stats["like_count"],
                "dislikeCount": stats["dislike_count"],
                "clickCount": stats["click_count"],
                "favoriteCount": stats["favorite_count"],
            },
            "recentFeedback": [
                {
                    "itemId": entry["item_id"],
                    "title": entry["title"],
                    "signal": entry["signal"],
                    "createdAt": entry["created_at"],
                }
                for entry in recent
            ],
        }

    # ------------------------------------------------------------------
    # Source requests & personal sources (用户主动订阅信息源)
    # ------------------------------------------------------------------

    @app.post("/api/source-requests")
    async def submit_source_request(
        payload: SourceRequestCreate, request: Request
    ) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        # agent 同步完成 LLM 分析 + URL 校验 + 落库，最坏约 80s，内网可接受
        row = await source_agent.handle_source_request(
            app.state.settings, db_path, user_id=user["id"], **payload.model_dump()
        )
        return {"request": _source_request_payload(row)}

    @app.get("/api/source-requests/mine")
    async def list_my_source_requests(request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        rows = await localdb.list_user_source_requests(db_path, user["id"])
        return {"requests": [_source_request_payload(row) for row in rows]}

    @app.get("/api/sources/mine")
    async def list_my_sources(request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        rows = await localdb.list_user_sources(db_path, user["id"])
        return {"sources": [_user_source_payload(row) for row in rows]}

    @app.delete("/api/sources/mine/{source_id}")
    async def delete_my_source(source_id: int, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        removed = await localdb.remove_user_source(db_path, user["id"], source_id)
        if not removed:
            raise HTTPException(status_code=404, detail="source not found")
        return {"ok": True}

    # ------------------------------------------------------------------
    # Static frontend hosting (SPA fallback)
    # ------------------------------------------------------------------

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_frontend(full_path: str) -> Response:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="not found")
        root = app.state.static_dir.resolve()
        index = root / "index.html"
        if not index.is_file():
            return JSONResponse(
                status_code=503,
                content={
                    "detail": "frontend static build not found; run `npm run build` in web/ first"
                },
            )
        candidate = (root / full_path).resolve()
        if not candidate.is_relative_to(root):
            raise HTTPException(status_code=404, detail="not found")
        if candidate.is_dir():
            candidate = candidate / "index.html"
        headers = None
        if full_path.startswith("_next/"):
            headers = {"Cache-Control": "public, max-age=31536000, immutable"}
            if not candidate.is_file():
                raise HTTPException(status_code=404, detail="not found")
        if not candidate.is_file():
            candidate = index
        return FileResponse(candidate, headers=headers)

    return app


app = create_app()
