"""FastAPI backend for the intranet autoNews site.

Serves the JSON API consumed by the web frontend (same origin, so no CORS)
and hosts the static Next.js export from ``web/out``. Users authenticate with
their nickname and password; a per-user opaque session token rides in the
``autonews_token`` HttpOnly cookie. All API payloads are camelCase; the
frontend builds against the field names below and they are part of the
contract.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import re
import secrets
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import orjson
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from autonews.web import admin, avatars, nickname_policy, passwords
from autonews.db import localdb
from autonews.agents import personalize, source_agent
from autonews.core.exceptions import StaleContentError
from autonews.core.settings import AppSettings, load_project_settings
from autonews.core.url_safety import configure_allowed_special_networks

logger = logging.getLogger(__name__)

COOKIE_NAME = "autonews_token"
COOKIE_MAX_AGE_SECONDS = 90 * 24 * 3600
ANALYTICS_VISITOR_COOKIE_NAME = "autonews_visitor"
ANALYTICS_SESSION_COOKIE_NAME = "autonews_analytics_session"
ANALYTICS_VISITOR_MAX_AGE_SECONDS = 365 * 24 * 3600
ANALYTICS_SESSION_MAX_AGE_SECONDS = 30 * 60
_ANALYTICS_COOKIE_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}\Z")
DEFAULT_PAGE_SIZE = 15
MAX_PAGE_SIZE = 50
RECENT_FEEDBACK_LIMIT = 20
# 留言板正文和标题上限与数据库/前端契约保持一致。正文采用纯文本存储，
# 不执行 HTML；前端负责按纯文本渲染，避免把讨论内容变成可执行标记。
BOARD_TITLE_MAX_LENGTH = 120
BOARD_BODY_MAX_LENGTH = 2000
BOARD_REPLY_MAX_LENGTH = 1000
BOARD_DEFAULT_PAGE_SIZE = 20
# JSON 信封余量：base64 上限 + 键名/引号/空白。用于在 Starlette 把整个 body
# 读进内存之前就按 Content-Length 拒掉超大上传（见 set_my_avatar）。
MAX_AVATAR_BODY_BYTES = avatars.MAX_AVATAR_BASE64_CHARS + 4096
REGISTRATION_REJECTION_LIMIT_MESSAGE = "该网络地址的注册申请已达到拒绝上限"
REGISTRATION_REQUEST_ALREADY_RESOLVED_MESSAGE = "注册申请已处理"
ADMIN_PASSWORD_SETUP_MESSAGE = (
    "管理员账号首次设密前，请先使用管理员共享口令验证身份"
)


# ---------------------------------------------------------------------------
# Request models (camelCase bodies)
# ---------------------------------------------------------------------------


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    nickname: str = Field(min_length=1, max_length=32)
    # SecretStr keeps model repr/logging safe.  The validation handler below
    # also removes rejected values from FastAPI's otherwise echoing 422 body.
    password: SecretStr = Field(
        min_length=passwords.MIN_PASSWORD_LENGTH,
        max_length=passwords.MAX_PASSWORD_LENGTH,
    )
    password_confirmation: SecretStr | None = Field(
        default=None,
        alias="passwordConfirmation",
        min_length=passwords.MIN_PASSWORD_LENGTH,
        max_length=passwords.MAX_PASSWORD_LENGTH,
    )

    @field_validator("nickname", mode="before")
    @classmethod
    def _strip_nickname_only(cls, value: Any) -> Any:
        # Password whitespace is significant and must never be silently
        # changed by the nickname's normalisation rule.
        return value.strip() if isinstance(value, str) else value


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    item_id: str = Field(alias="itemId", min_length=1)
    signal: Literal["like", "dislike"]
    on: bool = True


class ClickRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    item_id: str = Field(alias="itemId", min_length=1)


class PageViewRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    event_id: str = Field(
        alias="eventId",
        min_length=8,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    path: str = Field(min_length=1, max_length=512)

    @field_validator("path")
    @classmethod
    def _normalise_path(cls, value: str) -> str:
        if any(ord(character) < 32 for character in value):
            raise ValueError("path contains control characters")
        parsed = urlsplit(value)
        if parsed.scheme or parsed.netloc or not parsed.path.startswith("/"):
            raise ValueError("path must be an absolute application path")
        path = re.sub(r"/{2,}", "/", parsed.path)
        if path != "/":
            path = path.rstrip("/") or "/"
        if len(path) > 512:
            raise ValueError("path is too long")
        return path


class FavoriteRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    item_id: str = Field(alias="itemId", min_length=1)
    on: bool = True


class CommentRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    item_id: str = Field(alias="itemId", min_length=1)
    body: str = Field(min_length=1, max_length=1000)
    parent_id: int | None = Field(default=None, alias="parentId", ge=1)


class BoardPostRequest(BaseModel):
    """Create one site-wide discussion post.

    ``title`` is optional.  For compatibility with clients that call the
    message field ``content``, both names are accepted; a title-only payload
    is also useful for short notices and uses the title as its body.  At least
    one non-blank field is required.
    """

    model_config = ConfigDict(
        populate_by_name=True,
        str_strip_whitespace=True,
        extra="ignore",
    )

    title: str | None = Field(default=None, max_length=BOARD_TITLE_MAX_LENGTH)
    body: str | None = Field(default=None, max_length=BOARD_BODY_MAX_LENGTH)
    content: str | None = Field(default=None, max_length=BOARD_BODY_MAX_LENGTH)

    @model_validator(mode="after")
    def _normalise_body(self) -> "BoardPostRequest":
        # Prefer a non-blank ``body``; if a client sends an empty body together
        # with the compatibility ``content`` alias, use the latter instead of
        # silently turning an otherwise valid message into an empty post.
        body = self.body or self.content
        title = self.title or ""
        if not body:
            body = title
        if not body:
            raise ValueError("body or title is required")
        self.title = title
        self.body = body
        return self


class BoardReplyRequest(BaseModel):
    """Create a thread reply, optionally directed at an existing reply."""

    model_config = ConfigDict(
        populate_by_name=True,
        str_strip_whitespace=True,
        extra="ignore",
    )

    body: str | None = Field(default=None, max_length=BOARD_REPLY_MAX_LENGTH)
    content: str | None = Field(default=None, max_length=BOARD_REPLY_MAX_LENGTH)
    parent_id: int | None = Field(default=None, alias="parentId", ge=1)

    @model_validator(mode="after")
    def _normalise_body(self) -> "BoardReplyRequest":
        body = self.body or self.content
        if not body:
            raise ValueError("body is required")
        self.body = body
        return self


class NotificationsReadRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    # 不传 / null 表示全部标已读
    ids: list[int] | None = Field(default=None, max_length=100)

    @field_validator("ids")
    @classmethod
    def _ids_must_be_positive_and_unique(
        cls, value: list[int] | None
    ) -> list[int] | None:
        if value is None:
            return None
        if any(notification_id < 1 for notification_id in value):
            raise ValueError("notification ids must be positive")
        return list(dict.fromkeys(value))


class AvatarUploadRequest(BaseModel):
    """One normalized square avatar as standard base64.

    Deliberately carries no content type: the server sniffs the container from
    its magic bytes and ignores anything the client claims (see
    ``autonews.web.avatars``).  JSON rather than multipart keeps
    ``Content-Type: application/json`` a hard requirement on every
    state-changing endpoint — a cross-site HTML form cannot produce that
    header, and this application issues no CSRF tokens.
    """

    model_config = ConfigDict(populate_by_name=True)

    data_base64: str = Field(
        alias="dataBase64",
        min_length=1,
        max_length=avatars.MAX_AVATAR_BASE64_CHARS,
    )


class AdminBroadcastRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=5000)


class AdminSiteNoticeRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=localdb.SITE_NOTICE_MAX_LENGTH)
    expected_revision: int = Field(alias="expectedRevision", ge=1, strict=True)


class AdminSessionRequest(BaseModel):
    """Admin panel password submission.

    Whitespace is deliberately not stripped: the password is opaque and a
    trimmed submission must not silently match a different secret.
    """

    token: str = Field(min_length=1, max_length=512)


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
            "isAdmin": bool(user.get("is_admin", False)),
            # ``.get`` 是必需的：create_or_get_user 在首次注册时返回手工构造的
            # dict，硬下标会把登录路径 500 掉。
            "avatarVersion": user.get("avatar_version"),
            "createdAt": user["created_at"],
        },
        "stats": {
            "feedbackCount": stats["feedback_count"],
            "favoriteCount": stats["favorite_count"],
        },
    }


def _registration_request_payload(
    row: dict[str, Any], *, admin_view: bool = False
) -> dict[str, Any]:
    payload = {
        "id": row["id"],
        "nickname": row["nickname"],
        "status": row["status"],
        "createdAt": row["created_at"],
    }
    if admin_view:
        payload.update(
            {
                "ipAddress": row["ip_address"],
                "rejectionCount": row["rejection_count"],
                "resolvedAt": row["resolved_at"],
            }
        )
    return payload


def _site_notice_payload(notice: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": notice["content"],
        "revision": notice["revision"],
        "updatedAt": notice["updated_at"],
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
        "imageUrl": item["image_url"],
        "imageAlt": item["image_alt"],
        "imageSource": item["image_source"],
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
        "commentPreview": [
            _comment_payload(comment) for comment in stats["comment_preview"]
        ],
        "myFeedback": stats["my_feedback"],
        "isFavorite": stats["is_favorite"],
        # 是否来自用户个人订阅源；全局条目没有该键，自然为 False
        "personal": bool(item.get("personal", False)),
        "personalOrigin": item.get("origin"),
        "personalizationReasons": item.get("personalization_reasons") or [],
    }


def _comment_payload(comment: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": comment["id"],
        # 作者 id 让前端能拼出同源头像地址；昵称本来就对匿名访客可见。
        "userId": comment["user_id"],
        "nickname": comment["nickname"],
        "avatarVersion": comment.get("avatar_version"),
        "body": comment["body"],
        "parentId": comment.get("parent_id"),
        "replyToNickname": comment.get("reply_to_nickname"),
        "createdAt": comment["created_at"],
    }


def _board_author_payload(row: dict[str, Any]) -> dict[str, Any]:
    """Small public author object shared by board posts and replies."""

    return {
        "id": row.get("user_id"),
        "nickname": row.get("nickname"),
        "avatarVersion": row.get("avatar_version"),
    }


def _board_reply_payload(reply: dict[str, Any]) -> dict[str, Any]:
    """Serialize a board reply using the same author fields as comments."""

    payload = {
        "id": reply["id"],
        "postId": reply["post_id"],
        "userId": reply.get("user_id"),
        "nickname": reply.get("nickname"),
        "avatarVersion": reply.get("avatar_version"),
        "body": reply["body"],
        "createdAt": reply["created_at"],
        # These fields let clients render directed replies in a flat thread,
        # using the same mention treatment as article comments.
        "parentId": reply.get("parent_id"),
        "replyToNickname": reply.get("reply_to_nickname"),
        "author": _board_author_payload(reply),
    }
    return payload


def _board_post_payload(
    post: dict[str, Any], replies: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Serialize one global discussion post and its optional reply list."""

    reply_payloads = (
        [_board_reply_payload(reply) for reply in replies] if replies is not None else []
    )
    payload = {
        "id": post["id"],
        # The storage schema keeps an empty string for the optional title;
        # expose the absence as JSON null so clients can distinguish a
        # title-less message from a real heading.
        "title": post.get("title") or None,
        "body": post["body"],
        "userId": post.get("user_id"),
        "nickname": post.get("nickname"),
        "avatarVersion": post.get("avatar_version"),
        "createdAt": post["created_at"],
        "updatedAt": post.get("updated_at") or post["created_at"],
        "replyCount": int(post.get("reply_count") or 0),
        "author": _board_author_payload(post),
        "replies": reply_payloads,
    }
    return payload


def _notification_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "type": row["type"],
        "title": row["title"],
        "content": row["content"],
        "itemId": row.get("item_id"),
        "itemTitle": row.get("item_title"),
        "fromNickname": row.get("actor_nickname"),
        "excerpt": row.get("excerpt"),
        "commentId": row.get("comment_id"),
        "metadata": row.get("metadata") or {},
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


def _interest_subscription_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "name": row["name"],
        "rawText": row["raw_text"],
        "query": row["query"],
        "topicIds": row["topic_ids"],
        "status": row["status"],
        "weight": row["weight"],
        "expiresAt": row["expires_at"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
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


def _if_none_match_matches(header: str | None, etag: str) -> bool:
    """RFC 9110 If-None-Match: ``*``, or any listed (possibly weak) tag."""

    if not header:
        return False
    for candidate in header.split(","):
        candidate = candidate.strip()
        if candidate == "*":
            return True
        if candidate.startswith("W/"):
            candidate = candidate[2:]
        if candidate == etag:
            return True
    return False


def _analytics_cookie_token(request: Request, name: str) -> str | None:
    """Return one well-formed server-issued analytics token, if present."""

    value = request.cookies.get(name)
    if not value or _ANALYTICS_COOKIE_TOKEN_PATTERN.fullmatch(value) is None:
        return None
    return value


def _analytics_cookie_hash(kind: Literal["visitor", "session"], token: str) -> str:
    """Domain-separate anonymous identifiers before they reach SQLite."""

    prefix = f"autonews:analytics:{kind}:v1\0".encode()
    return hashlib.sha256(prefix + token.encode()).hexdigest()


def _analytics_cookie_token_from_event(
    kind: Literal["visitor", "session"], event_id: str
) -> str:
    """Derive a stable fallback so a lost Set-Cookie retry keeps its identity."""

    prefix = f"autonews:analytics:{kind}:cookie:v1\0".encode()
    digest = hashlib.sha256(prefix + event_id.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _set_analytics_cookie(
    response: Response,
    request: Request,
    *,
    name: str,
    value: str,
    max_age: int,
) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/",
    )


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------


def create_app(settings: AppSettings | None = None) -> FastAPI:
    settings = settings or load_project_settings(require_openai_key=False)
    configure_allowed_special_networks(settings.tun_fake_ip_cidrs)
    app = FastAPI(title="autonews")
    app.state.settings = settings
    app.state.db_path = settings.local_web_db_path
    app.state.db_ready = False
    app.state.static_dir = settings.web_static_dir
    # 管理面板的口令爆破节流器（进程内，见 admin.FailureTracker）。
    app.state.admin_failures = admin.FailureTracker()
    # 普通账号密码失败使用独立计数，避免面板恢复口令和个人登录互相锁定。
    app.state.user_login_failures = admin.FailureTracker()

    @app.exception_handler(RequestValidationError)
    async def request_validation_response(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Preserve FastAPI's 422 shape without reflecting submitted secrets."""

        sensitive_fields = {"password", "passwordConfirmation", "token"}
        errors: list[dict[str, Any]] = []
        for raw_error in exc.errors():
            error = dict(raw_error)
            location = {str(part) for part in error.get("loc", ())}
            if location & sensitive_fields and "input" in error:
                error["input"] = "[redacted]"
            errors.append(error)
        return JSONResponse(
            status_code=422,
            content={"detail": jsonable_encoder(errors)},
        )

    @app.exception_handler(StaleContentError)
    async def stale_content_response(
        _request: Request, _exc: StaleContentError
    ) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": "item not found"})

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
            await localdb.ensure_page_view_analytics_timezone(
                app.state.db_path,
                app.state.settings.analytics_timezone,
            )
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

    def has_shared_admin_session(request: Request) -> bool:
        configured = app.state.settings.admin_token
        cookie = request.cookies.get(admin.COOKIE_NAME)
        return bool(
            configured
            and cookie
            and admin.verify_session(configured, cookie)
        )

    def owns_user_session(request: Request, user: dict[str, Any]) -> bool:
        cookie = request.cookies.get(COOKIE_NAME)
        if not cookie:
            return False
        return secrets.compare_digest(
            str(user["token"]).encode(),
            cookie.encode(),
        )

    def client_host(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def registration_client_ip(request: Request) -> str:
        """Return a canonical peer IP without trusting forwarding headers."""

        if request.client is None:
            raise HTTPException(
                status_code=503,
                detail="无法确认注册申请来源，请稍后再试",
            )
        try:
            return localdb.normalize_registration_ip_address(request.client.host)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="注册申请来源地址无效",
            ) from None

    async def require_item(db_path: Path, item_id: str) -> dict[str, Any]:
        item = await localdb.get_item(db_path, item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        return item

    async def require_visible_item(
        db_path: Path, item_id: str, user: dict[str, Any] | None
    ) -> dict[str, Any]:
        """Require public-edition membership or this user's own membership."""

        item = await require_item(db_path, item_id)
        if await localdb.get_latest_edition_membership(db_path, item_id) is not None:
            return item
        if user is not None and await localdb.get_latest_user_edition_membership(
            db_path, user["id"], item_id
        ) is not None:
            return item
        # Do not reveal whether a private item exists.
        raise HTTPException(status_code=404, detail="item not found")

    # ------------------------------------------------------------------
    # Public site notice
    # ------------------------------------------------------------------

    @app.get("/api/site-notice")
    async def site_notice() -> dict:
        db_path = await ensure_db()
        return _site_notice_payload(await localdb.get_site_notice(db_path))

    # ------------------------------------------------------------------
    # Identity
    # ------------------------------------------------------------------

    @app.post("/api/users")
    async def create_or_login(
        payload: CreateUserRequest, response: Response, request: Request
    ) -> dict:
        """Register, set a legacy account's first password, or log in."""

        submitted_password = payload.password.get_secret_value()
        submitted_confirmation = (
            payload.password_confirmation.get_secret_value()
            if payload.password_confirmation is not None
            else None
        )

        try:
            nickname_policy.ensure_nickname_allowed(payload.nickname)
        except nickname_policy.NicknamePolicyError:
            host = client_host(request)
            logger.warning("blocked reserved nickname attempt from %s", host)
            raise HTTPException(
                status_code=403,
                detail=nickname_policy.NICKNAME_UNAVAILABLE_MESSAGE,
            ) from None

        db_path = await ensure_db()
        user = await localdb.get_user_by_nickname(db_path, payload.nickname)
        if user is None:
            try:
                nickname_policy.ensure_registration_nickname_allowed(payload.nickname)
            except nickname_policy.NicknameRegistrationError:
                host = registration_client_ip(request)
                try:
                    registration_request = await localdb.submit_registration_request(
                        db_path,
                        payload.nickname,
                        ip_address=host,
                    )
                except localdb.RegistrationRequestLimitReached:
                    logger.warning(
                        "blocked registration application after rejection limit from %s",
                        host,
                    )
                    raise HTTPException(
                        status_code=403,
                        detail=REGISTRATION_REJECTION_LIMIT_MESSAGE,
                    ) from None
                except localdb.RegistrationRequestUserExists:
                    # An administrator approved the request between the first
                    # nickname lookup and the transactional submission check.
                    user = await localdb.get_user_by_nickname(
                        db_path, payload.nickname
                    )
                    if user is None:
                        raise HTTPException(
                            status_code=409, detail="user state changed"
                        ) from None
                else:
                    logger.info(
                        "registration application id=%s accepted from %s",
                        registration_request["id"],
                        host,
                    )
                    response.status_code = 202
                    return {
                        "registrationRequest": _registration_request_payload(
                            registration_request
                        )
                    }
            else:
                user = await localdb.create_or_get_user(
                    db_path, payload.nickname, token=localdb.new_user_token()
                )

        host = client_host(request)
        failure_key = f"{host}\0{payload.nickname.casefold()}"
        if not user.get("password_hash"):
            allow_admin_setup = owns_user_session(
                request, user
            ) or has_shared_admin_session(request)
            if user.get("is_admin") and not allow_admin_setup:
                logger.warning(
                    "blocked administrator password setup without recovery session from %s",
                    host,
                )
                raise HTTPException(
                    status_code=403,
                    detail=ADMIN_PASSWORD_SETUP_MESSAGE,
                )
            if submitted_confirmation is None:
                # Do not issue a transitional user cookie.  The second request
                # confirms the desired password before the account is claimed.
                return {
                    "passwordSetupRequired": {
                        "nickname": user["nickname"],
                    }
                }
            if not secrets.compare_digest(
                submitted_password.encode(), submitted_confirmation.encode()
            ):
                raise HTTPException(status_code=400, detail="两次输入的密码不一致")

            encoded_hash = await passwords.hash_password(submitted_password)
            setup_status, updated_user = await localdb.set_initial_user_password(
                db_path,
                user["id"],
                password_hash=encoded_hash,
                allow_admin_setup=allow_admin_setup,
            )
            if setup_status == "missing" or updated_user is None:
                raise HTTPException(status_code=409, detail="user no longer exists")
            if setup_status == "admin_authorization_required":
                raise HTTPException(
                    status_code=403,
                    detail=ADMIN_PASSWORD_SETUP_MESSAGE,
                )
            if setup_status == "already_set" and not await passwords.verify_password(
                submitted_password, str(updated_user.get("password_hash") or "")
            ):
                delay = app.state.user_login_failures.record_failure(failure_key)
                logger.warning(
                    "failed user login after concurrent password setup from %s "
                    "(next attempt delayed %.0fs)",
                    host,
                    delay,
                )
                raise HTTPException(status_code=401, detail="姓名或密码错误")
            user = updated_user
        else:
            retry_after = app.state.user_login_failures.retry_after(failure_key)
            if retry_after > 0:
                logger.warning(
                    "throttled user login attempt from %s (%.0fs remaining)",
                    host,
                    retry_after,
                )
                raise HTTPException(
                    status_code=429,
                    detail="尝试过于频繁，请稍后再试",
                    headers={"Retry-After": str(int(retry_after) + 1)},
                )
            if not await passwords.verify_password(
                submitted_password, str(user["password_hash"])
            ):
                delay = app.state.user_login_failures.record_failure(failure_key)
                logger.warning(
                    "failed user login from %s (next attempt delayed %.0fs)",
                    host,
                    delay,
                )
                raise HTTPException(status_code=401, detail="姓名或密码错误")

        app.state.user_login_failures.record_success(failure_key)
        analytics_visitor_token = _analytics_cookie_token(
            request, ANALYTICS_VISITOR_COOKIE_NAME
        )
        analytics_session_token = _analytics_cookie_token(
            request, ANALYTICS_SESSION_COOKIE_NAME
        )
        login = await localdb.record_user_login(
            db_path,
            user["id"],
            ip_address=host,
            analytics_visitor_hash=(
                _analytics_cookie_hash("visitor", analytics_visitor_token)
                if analytics_visitor_token and analytics_session_token
                else None
            ),
            analytics_session_hash=(
                _analytics_cookie_hash("session", analytics_session_token)
                if analytics_visitor_token and analytics_session_token
                else None
            ),
        )
        if login is None:
            # An administrator may have deleted the account between nickname
            # lookup and this write.  Do not issue a cookie or call that
            # request a successful login without an audit event.
            raise HTTPException(status_code=409, detail="user no longer exists")
        response.set_cookie(
            COOKIE_NAME,
            user["token"],
            max_age=COOKIE_MAX_AGE_SECONDS,
            httponly=True,
            secure=request.url.scheme == "https",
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

    @app.post("/api/analytics/page-view")
    async def record_analytics_page_view(
        payload: PageViewRequest, request: Request, response: Response
    ) -> dict:
        """Record one real frontend navigation, including anonymous visits."""

        # The management interface observes traffic; it must not generate its
        # own traffic.  Match case-insensitively because the static SPA fallback
        # also serves paths whose casing differs from the canonical route.
        analytics_path = payload.path
        folded_path = analytics_path.casefold()
        if folded_path == "/admin" or folded_path.startswith("/admin/"):
            return {"ok": True, "recorded": False}

        db_path = await ensure_db()
        user = await current_user(request)
        visitor_token = _analytics_cookie_token(
            request, ANALYTICS_VISITOR_COOKIE_NAME
        ) or _analytics_cookie_token_from_event("visitor", payload.event_id)
        session_token = _analytics_cookie_token(
            request, ANALYTICS_SESSION_COOKIE_NAME
        ) or _analytics_cookie_token_from_event("session", payload.event_id)
        recorded = await localdb.record_page_view(
            db_path,
            event_id=payload.event_id,
            user_id=int(user["id"]) if user else None,
            visitor_hash=_analytics_cookie_hash("visitor", visitor_token),
            session_hash=_analytics_cookie_hash("session", session_token),
            path=analytics_path,
            analytics_timezone=app.state.settings.analytics_timezone,
        )
        # Both cookies slide on actual navigation.  The visitor cookie therefore
        # stays stable for a year since the person's most recent visit, while a
        # 30-minute gap naturally starts a new shared browser session.
        _set_analytics_cookie(
            response,
            request,
            name=ANALYTICS_VISITOR_COOKIE_NAME,
            value=visitor_token,
            max_age=ANALYTICS_VISITOR_MAX_AGE_SECONDS,
        )
        _set_analytics_cookie(
            response,
            request,
            name=ANALYTICS_SESSION_COOKIE_NAME,
            value=session_token,
            max_age=ANALYTICS_SESSION_MAX_AGE_SECONDS,
        )
        return {"ok": True, "recorded": recorded}

    @app.get("/api/users/{user_id}/avatar")
    async def user_avatar(
        user_id: int,
        request: Request,
        v: str | None = Query(default=None, max_length=64),
    ) -> Response:
        """Serve one user's avatar bytes.

        Public on purpose.  Comment author nicknames are already visible to
        anonymous intranet visitors (``GET /api/comments`` takes no session),
        and in split-deploy development the browser will not send the HttpOnly
        cookie cross-origin, so an authenticated variant simply would not
        work.  A user without an avatar and an unknown id are indistinguishable.
        """

        db_path = await ensure_db()
        avatar = await localdb.get_user_avatar(db_path, user_id)
        if avatar is None:
            raise HTTPException(status_code=404, detail="avatar not found")
        version = str(avatar["version"])
        etag = f'"{version}"'
        headers = {
            "ETag": etag,
            # 内容寻址：只有 ?v 命中当前版本才允许长缓存。裸地址不带版本，
            # 一旦长缓存就会在换图后继续发旧图 —— 这里的 no-store 是有意的。
            "Cache-Control": (
                "public, max-age=31536000, immutable" if v == version else "no-store"
            ),
            # 与应用同源，且项目没有 CSP：nosniff 是内容类型的唯一防线。
            "X-Content-Type-Options": "nosniff",
            # 不带 filename：Starlette 用 latin-1 编码响应头，中文昵称会 500。
            "Content-Disposition": "inline",
        }
        if _if_none_match_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        return Response(
            content=avatar["data"],
            media_type=str(avatar["content_type"]),
            headers=headers,
        )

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
        def decorate(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
            for row in rows:
                row["personal"] = row.get("origin") in {"source", "interest"}
                row["explore"] = bool(row.get("explore")) or (
                    row.get("origin") == "explore"
                )
            return rows

        async def effective_page(
            after: tuple[str, int, str] | None,
        ) -> tuple[list[dict[str, Any]], str | None]:
            rows = await localdb.list_effective_user_feed_page(
                db_path, user["id"], after=after, limit=limit + 1
            )
            page = decorate(rows[:limit])
            if len(rows) > limit and page:
                last = page[-1]
                return page, _encode_cursor(
                    {"u": [last["report_date"], last["rank"], last["id"]]}
                )
            return page, None

        if decoded is not None and "g" in decoded:
            return await _global_page(db_path, decoded, limit)
        if decoded is not None and "u" in decoded:
            key = decoded.get("u")
            if not (isinstance(key, list) and len(key) == 3):
                raise HTTPException(status_code=400, detail="invalid cursor")
            after = (str(key[0]), int(key[1]), str(key[2]))
            return await effective_page(after)
        offset = 0
        if decoded is not None:
            position = decoded.get("p")
            if not isinstance(position, int) or position < 0:
                raise HTTPException(status_code=400, detail="invalid cursor")
            offset = position
        report_date, global_items = await localdb.list_latest_edition_items(db_path)
        if report_date is None:
            return [], None
        personal_items = await localdb.list_user_edition_items(
            db_path, report_date, user["id"]
        )
        if await localdb.is_complete_user_edition(db_path, report_date, user["id"]):
            # 新版逐日物化；按个人 edition 历史翻页，而非翻完今天后
            # 回到昨日的公共版。
            return await effective_page(None)
        else:
            # 兼容历史数据：旧版 user_edition_items 只存最多 3 条个人补充。
            for item in global_items:
                item["personal"] = False
            by_id = {item["id"]: item for item in global_items}
            for item in personal_items:
                existing = by_id.get(item["id"])
                if existing is not None:
                    existing["personal"] = True
                else:
                    item["personal"] = True
                    by_id[item["id"]] = item
                    global_items.append(item)
            weights = {
                row["topic_id"]: row["weight"]
                for row in await localdb.list_user_topic_weights(db_path, user["id"])
            }
            feedback_count = await localdb.count_user_feedback(db_path, user["id"])
            explicit_count = await localdb.count_explicit_interest_evidence(
                db_path, user["id"]
            )
            if not personal_items and feedback_count == 0 and explicit_count == 0:
                # 当天日报生成后才注册的用户尚无物化个人版；首次访问仍应与
                # 公共版完全同序，直到下一次生成或用户表达了偏好。
                ranked = global_items
            else:
                ranked = personalize.rank_items_for_user(
                    global_items, weights, feedback_count + explicit_count * 3
                )
        page = ranked[offset : offset + limit]
        if not page:
            # An empty latest run (or a legacy offset at its end) must not cut
            # off older effective history. Continue strictly before this date.
            return await effective_page((report_date, 2**31 - 1, ""))
        next_cursor = None
        if offset + limit < len(ranked):
            next_cursor = _encode_cursor({"p": offset + limit})
        elif page:
            next_cursor = _encode_cursor({"u": [report_date, 2**31 - 1, ""]})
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
        user = await current_user(request)
        item = await require_visible_item(db_path, item_id, user)
        membership = await localdb.get_latest_edition_membership(db_path, item_id)
        user_membership = (
            await localdb.get_latest_user_edition_membership(
                db_path, user["id"], item_id
            )
            if user
            else None
        )
        if user_membership is not None and (
            membership is None
            or user_membership["report_date"] >= membership["report_date"]
        ):
            membership = user_membership
            item["origin"] = user_membership["origin"]
            item["personalization_reasons"] = user_membership[
                "personalization_reasons"
            ]
            item["personal"] = user_membership["origin"] in {
                "source",
                "interest",
            }
            item["explore"] = bool(item.get("explore")) or (
                user_membership["origin"] == "explore"
            )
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
        await require_visible_item(db_path, payload.item_id, user)
        my_feedback = await localdb.set_user_feedback(
            db_path,
            user["id"],
            payload.item_id,
            payload.signal,
            on=payload.on,
            require_item=True,
        )
        await personalize.apply_feedback(
            db_path,
            user["id"],
            payload.item_id,
            payload.signal,
            on=payload.on,
            recompute=True,
        )
        return {"ok": True, "myFeedback": my_feedback}

    @app.post("/api/click")
    async def submit_click(payload: ClickRequest, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        await require_visible_item(db_path, payload.item_id, user)
        # 每次打开原文都保留 raw event；画像用 click 弱信号仍按用户/条目
        # 去重。事件、首次信号与画像重放在数据层的同一事务内提交。
        feedback_added = await localdb.record_original_open(
            db_path,
            user["id"],
            payload.item_id,
            require_item=True,
        )
        if feedback_added is None:
            raise HTTPException(status_code=409, detail="user no longer exists")
        return {"ok": True}

    @app.post("/api/expand")
    async def submit_expand(payload: ClickRequest, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        await require_visible_item(db_path, payload.item_id, user)
        event_id = await localdb.record_interaction_event(
            db_path,
            user["id"],
            payload.item_id,
            "expand",
            require_item=True,
        )
        if event_id is None:
            raise HTTPException(status_code=409, detail="user no longer exists")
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
        await require_visible_item(db_path, payload.item_id, user)
        is_favorite = await localdb.set_favorite(
            db_path,
            user["id"],
            payload.item_id,
            on=payload.on,
            require_item=True,
        )
        return {"ok": True, "isFavorite": is_favorite}

    @app.get("/api/comments")
    async def list_item_comments(
        request: Request,
        item_id: str = Query(alias="itemId", min_length=1),
    ) -> dict:
        db_path = await ensure_db()
        await require_visible_item(db_path, item_id, await current_user(request))
        comments = await localdb.list_comments(db_path, item_id)
        return {"comments": [_comment_payload(comment) for comment in comments]}

    @app.post("/api/comments")
    async def create_comment(payload: CommentRequest, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        await require_visible_item(db_path, payload.item_id, user)
        parent = None
        if payload.parent_id is not None:
            parent = await localdb.get_comment(db_path, payload.parent_id)
            if parent is None or parent["item_id"] != payload.item_id:
                raise HTTPException(status_code=400, detail="invalid parent comment")
        comment = await localdb.add_comment(
            db_path,
            user["id"],
            payload.item_id,
            payload.body,
            parent_id=payload.parent_id,
            require_item=True,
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
                require_item=True,
            )
        comment["nickname"] = user["nickname"]
        comment["avatar_version"] = user.get("avatar_version")
        comment["reply_to_nickname"] = parent["nickname"] if parent else None
        return {"comment": _comment_payload(comment)}

    # ------------------------------------------------------------------
    # Site-wide discussion board
    # ------------------------------------------------------------------

    def normalize_board_sort(value: str) -> Literal["latest", "popular"]:
        normalized = value.casefold().strip()
        if normalized in {"latest", "newest", "recent"}:
            return "latest"
        if normalized in {"popular", "hot", "most-replied"}:
            return "popular"
        raise HTTPException(status_code=400, detail="invalid board sort")

    def decode_board_cursor(
        raw: str | None, sort: Literal["latest", "popular"]
    ) -> tuple[int, int] | None:
        if raw is None:
            return None
        decoded = _decode_cursor(raw)
        key = decoded.get("b")
        if not (isinstance(key, list) and len(key) == 3):
            raise HTTPException(status_code=400, detail="invalid cursor")
        cursor_sort, order_key, post_id = key
        if cursor_sort != sort:
            raise HTTPException(status_code=400, detail="invalid cursor")
        if type(order_key) is not int or type(post_id) is not int:
            raise HTTPException(status_code=400, detail="invalid cursor")
        if order_key < 0 or post_id < 1:
            raise HTTPException(status_code=400, detail="invalid cursor")
        return order_key, post_id

    async def board_post_with_replies(
        db_path: Path, post: dict[str, Any]
    ) -> dict[str, Any]:
        replies = await localdb.list_board_replies(db_path, int(post["id"]))
        return _board_post_payload(post, replies)

    @app.get("/api/board")
    async def list_board(
        sort: str = Query(default="latest", max_length=32),
        cursor: str | None = Query(default=None, max_length=512),
        limit: int = Query(
            default=BOARD_DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE
        ),
        include_replies: bool = Query(default=True, alias="includeReplies"),
    ) -> dict:
        """Public board listing with stable pagination and optional replies."""

        db_path = await ensure_db()
        normalized_sort = normalize_board_sort(sort)
        after = decode_board_cursor(cursor, normalized_sort)
        rows, total = await localdb.list_board_posts(
            db_path,
            sort=normalized_sort,
            after=after,
            limit=limit + 1,
        )
        page = rows[:limit]
        reply_map = (
            await localdb.list_board_replies_for_posts(
                db_path, [int(post["id"]) for post in page]
            )
            if include_replies
            else {}
        )
        posts = [
            _board_post_payload(post, reply_map.get(int(post["id"]), []))
            for post in page
        ]
        next_cursor = None
        if len(rows) > limit and page:
            last = page[-1]
            order_key = (
                int(last.get("reply_count") or 0)
                if normalized_sort == "popular"
                else int(last["id"])
            )
            next_cursor = _encode_cursor(
                {"b": [normalized_sort, order_key, int(last["id"])]}
            )
        return {"posts": posts, "total": total, "nextCursor": next_cursor}

    @app.get("/api/board/posts/{post_id}")
    async def get_board_post(post_id: int) -> dict:
        """Public detail endpoint for one discussion thread."""

        db_path = await ensure_db()
        post = await localdb.get_board_post(db_path, post_id)
        if post is None:
            raise HTTPException(status_code=404, detail="board post not found")
        return {"post": await board_post_with_replies(db_path, post)}

    @app.get("/api/board/posts/{post_id}/replies")
    async def get_board_replies(post_id: int) -> dict:
        """Public reply list for clients that load a thread incrementally."""

        db_path = await ensure_db()
        post = await localdb.get_board_post(db_path, post_id)
        if post is None:
            raise HTTPException(status_code=404, detail="board post not found")
        replies = await localdb.list_board_replies(db_path, post_id)
        return {"replies": [_board_reply_payload(reply) for reply in replies]}

    @app.post("/api/board/posts")
    async def create_board_post(
        payload: BoardPostRequest, request: Request
    ) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        try:
            post = await localdb.create_board_post(
                db_path,
                int(user["id"]),
                title=payload.title,
                body=payload.body or "",
            )
        except ValueError:
            # The account can be removed between ``require_user`` and the
            # write transaction.  Do not turn that expected state transition
            # into an internal error (and never issue a post for a dead user).
            raise HTTPException(status_code=409, detail="user no longer exists") from None
        # Re-read to attach the authoritative nickname/avatar from the users
        # table instead of copying any identity fields supplied by the client.
        stored = await localdb.get_board_post(db_path, int(post["id"]))
        if stored is None:
            raise HTTPException(status_code=409, detail="board post changed")
        return {"ok": True, "post": _board_post_payload(stored, [])}

    @app.post("/api/board/posts/{post_id}/replies")
    async def create_board_reply(
        post_id: int, payload: BoardReplyRequest, request: Request
    ) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        try:
            reply = await localdb.create_board_reply(
                db_path,
                int(user["id"]),
                post_id,
                body=payload.body or "",
                parent_id=payload.parent_id,
            )
        except localdb.InvalidBoardReplyParentError:
            raise HTTPException(
                status_code=400, detail="invalid parent board reply"
            ) from None
        except LookupError:
            raise HTTPException(
                status_code=404, detail="board post not found"
            ) from None
        except ValueError:
            # Same delete-vs-write race handling as post creation above.
            raise HTTPException(status_code=409, detail="user no longer exists") from None
        stored = await localdb.get_board_reply(db_path, int(reply["id"]))
        if stored is None:
            raise HTTPException(status_code=409, detail="board reply changed")
        return {"ok": True, "reply": _board_reply_payload(stored)}

    @app.delete("/api/board/posts/{post_id}")
    async def delete_board_post(post_id: int, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        post = await localdb.get_board_post(db_path, post_id)
        if post is None:
            raise HTTPException(status_code=404, detail="board post not found")
        if int(post["user_id"]) != int(user["id"]):
            raise HTTPException(status_code=403, detail="forbidden")
        if not await localdb.delete_board_post(db_path, post_id, int(user["id"])):
            raise HTTPException(status_code=404, detail="board post not found")
        return {"ok": True}

    @app.delete("/api/board/replies/{reply_id}")
    async def delete_board_reply(reply_id: int, request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        reply = await localdb.get_board_reply(db_path, reply_id)
        if reply is None:
            raise HTTPException(status_code=404, detail="board reply not found")
        if int(reply["user_id"]) != int(user["id"]):
            raise HTTPException(status_code=403, detail="forbidden")
        if not await localdb.delete_board_reply(db_path, reply_id, int(user["id"])):
            raise HTTPException(status_code=404, detail="board reply not found")
        return {"ok": True}

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------

    @app.get("/api/notifications")
    async def list_my_notifications(
        request: Request,
        cursor: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
    ) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        before_id = None
        if cursor is not None:
            decoded = _decode_cursor(cursor)
            before_id = decoded.get("n")
            if type(before_id) is not int or before_id < 1:
                raise HTTPException(status_code=400, detail="invalid cursor")
        rows, unread = await localdb.list_notifications(
            db_path,
            user["id"],
            before_id=before_id,
            limit=limit + 1,
        )
        page = rows[:limit]
        next_cursor = (
            _encode_cursor({"n": page[-1]["id"]})
            if len(rows) > limit and page
            else None
        )
        response = {
            "notifications": [_notification_payload(row) for row in page],
            "unreadCount": unread,
        }
        # Keep the historical exact empty response while exposing an opaque
        # cursor on every non-empty (or explicitly paged) inbox response.
        if page or cursor is not None:
            response["nextCursor"] = next_cursor
        return response

    @app.get("/api/notifications/unread-count")
    async def unread_notification_count(request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        return {
            "unreadCount": await localdb.count_unread_notifications(
                db_path, user["id"]
            )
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
                "originalOpenCount30d": stats["original_open_count_30d"],
                "expandCount30d": stats["expand_count_30d"],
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

    @app.post("/api/profile/avatar")
    async def set_my_avatar(request: Request) -> dict:
        """Replace this user's single avatar.

        The body is read manually so Content-Length can be refused before
        Starlette buffers megabytes into memory: the model's ``max_length``
        only bounds the decode, not the transfer.  Same idiom as the admin
        broadcast route below.
        """

        db_path = await ensure_db()
        user = await require_user(request)
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_AVATAR_BODY_BYTES:
            raise HTTPException(
                status_code=413, detail=avatars.AVATAR_TOO_LARGE_MESSAGE
            )
        try:
            raw_payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid JSON body") from exc
        try:
            payload = AvatarUploadRequest.model_validate(raw_payload)
        except ValidationError as exc:
            raise RequestValidationError(exc.errors(), body=raw_payload) from exc
        try:
            avatar = avatars.decode_avatar_upload(payload.data_base64)
        except avatars.AvatarRejected as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        version = await localdb.set_user_avatar(
            db_path,
            user["id"],
            data=avatar.data,
            content_type=avatar.content_type,
            version=avatar.version,
        )
        if version is None:
            # 与 create_or_login 处理「请求中途被删号」的语义保持一致。
            raise HTTPException(status_code=409, detail="user no longer exists")
        logger.info(
            "avatar updated user id=%s %s %sB",
            user["id"],
            avatar.content_type,
            avatar.byte_size,
        )
        return {"ok": True, "avatarVersion": version}

    @app.delete("/api/profile/avatar")
    async def delete_my_avatar(request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        # 幂等：本来就没有头像也返回 ok，前端不需要区分。
        await localdb.delete_user_avatar(db_path, user["id"])
        return {"ok": True, "avatarVersion": None}

    # ------------------------------------------------------------------
    # Admin dashboard (monitoring plus explicitly scoped moderation writes)
    # ------------------------------------------------------------------

    def require_admin_enabled() -> str:
        """Return the configured admin password, or 404 when the panel is off.

        404 (rather than 401/403) keeps the panel's existence unobservable: an
        unauthenticated probe cannot distinguish "not configured" from "wrong
        password", and the response matches the static-hosting catch-all.
        """

        token = app.state.settings.admin_token
        if not token:
            raise HTTPException(status_code=404, detail="not found")
        return token

    async def require_admin(request: Request) -> None:
        configured = require_admin_enabled()
        cookie = request.cookies.get(admin.COOKIE_NAME)
        if cookie and admin.verify_session(configured, cookie):
            return
        user = await current_user(request)
        if user is not None and user.get("is_admin"):
            return
        raise HTTPException(status_code=401, detail="admin authentication required")

    @app.post("/api/admin/session")
    async def admin_login(
        payload: AdminSessionRequest, request: Request, response: Response
    ) -> dict:
        configured = require_admin_enabled()
        host = client_host(request)
        retry_after = app.state.admin_failures.retry_after(host)
        if retry_after > 0:
            logger.warning(
                "throttled admin login attempt from %s (%.0fs remaining)",
                host,
                retry_after,
            )
            raise HTTPException(
                status_code=429,
                detail="尝试过于频繁，请稍后再试",
                headers={"Retry-After": str(int(retry_after) + 1)},
            )
        if not admin.verify_token(configured, payload.token):
            delay = app.state.admin_failures.record_failure(host)
            logger.warning(
                "failed admin login from %s (next attempt delayed %.0fs)", host, delay
            )
            raise HTTPException(status_code=401, detail="口令不正确")
        app.state.admin_failures.record_success(host)
        logger.info("admin login succeeded from %s", host)
        response.set_cookie(
            admin.COOKIE_NAME,
            admin.session_value(configured),
            max_age=admin.COOKIE_MAX_AGE_SECONDS,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="lax",
            path="/",
        )
        return {"ok": True, "expiresIn": admin.COOKIE_MAX_AGE_SECONDS}

    @app.delete("/api/admin/session")
    async def admin_logout(response: Response) -> dict:
        # 登出不要求已认证：清 cookie 对未认证的调用方也是安全的空操作。
        require_admin_enabled()
        response.delete_cookie(admin.COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/api/admin/overview")
    async def admin_overview(request: Request) -> dict:
        await require_admin(request)
        db_path = await ensure_db()
        return await admin.build_overview(app.state.settings, db_path)

    @app.get("/api/admin/users")
    async def admin_users(request: Request) -> dict:
        await require_admin(request)
        db_path = await ensure_db()
        return await admin.build_user_list(
            db_path, analytics_timezone=app.state.settings.analytics_timezone
        )

    @app.get("/api/admin/board/posts")
    async def admin_board_posts(request: Request) -> dict:
        """List discussion posts for moderation without loading reply bodies."""

        # Parse only after authentication so malformed query strings cannot
        # reveal whether a deployment has the otherwise hidden admin panel.
        await require_admin(request)
        raw_sort = request.query_params.get("sort", "latest")
        raw_cursor = request.query_params.get("cursor")
        raw_limit = request.query_params.get("limit", str(BOARD_DEFAULT_PAGE_SIZE))
        if len(raw_sort) > 32:
            raise HTTPException(status_code=400, detail="invalid board sort")
        if raw_cursor is not None and len(raw_cursor) > 512:
            raise HTTPException(status_code=400, detail="invalid cursor")
        if len(raw_limit) > 2 or not re.fullmatch(r"[1-9]\d*", raw_limit):
            raise HTTPException(status_code=400, detail="invalid limit")
        limit = int(raw_limit)
        if limit > MAX_PAGE_SIZE:
            raise HTTPException(status_code=400, detail="invalid limit")

        db_path = await ensure_db()
        normalized_sort = normalize_board_sort(raw_sort)
        after = decode_board_cursor(raw_cursor, normalized_sort)
        rows, total = await localdb.list_board_posts(
            db_path,
            sort=normalized_sort,
            after=after,
            limit=limit + 1,
        )
        page = rows[:limit]
        next_cursor = None
        if len(rows) > limit and page:
            last = page[-1]
            order_key = (
                int(last.get("reply_count") or 0)
                if normalized_sort == "popular"
                else int(last["id"])
            )
            next_cursor = _encode_cursor(
                {"b": [normalized_sort, order_key, int(last["id"])]}
            )
        return {
            "posts": [_board_post_payload(post) for post in page],
            "total": total,
            "nextCursor": next_cursor,
        }

    @app.delete("/api/admin/board/posts/{post_id}")
    async def admin_delete_board_post(post_id: str, request: Request) -> dict:
        """Delete any discussion thread while preserving its author's account."""

        await require_admin(request)
        if not re.fullmatch(r"[1-9]\d{0,18}", post_id):
            raise HTTPException(status_code=400, detail="invalid board post id")
        post_id_value = int(post_id)
        if post_id_value > 2**63 - 1:
            raise HTTPException(status_code=400, detail="invalid board post id")
        db_path = await ensure_db()
        post = await localdb.get_board_post(db_path, post_id_value)
        if post is None:
            raise HTTPException(status_code=404, detail="board post not found")
        author_id = int(post["user_id"])
        if not await localdb.delete_board_post(db_path, post_id_value, author_id):
            raise HTTPException(status_code=404, detail="board post not found")
        logger.info(
            "admin deleted board post id=%s author_id=%s", post_id_value, author_id
        )
        return {"ok": True}

    @app.put("/api/admin/site-notice")
    async def admin_update_site_notice(request: Request) -> dict:
        # Preserve the hidden-admin contract by authenticating before parsing
        # or validating the body, matching the broadcast endpoint below.
        await require_admin(request)
        try:
            raw_payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid JSON body") from exc
        try:
            payload = AdminSiteNoticeRequest.model_validate(raw_payload)
        except ValidationError as exc:
            raise RequestValidationError(exc.errors(), body=raw_payload) from exc
        db_path = await ensure_db()
        try:
            notice = await localdb.update_site_notice(
                db_path,
                payload.content,
                expected_revision=payload.expected_revision,
            )
        except localdb.StaleSiteNoticeError:
            raise HTTPException(
                status_code=409,
                detail="站点通知已被其他管理员更新，请重新载入后再编辑",
            ) from None
        logger.info("admin published site notice revision=%s", notice["revision"])
        return _site_notice_payload(notice)

    @app.post("/api/admin/notifications/broadcast")
    async def admin_broadcast_notification(request: Request) -> dict:
        # Authenticate before reading or validating the body. This preserves
        # the admin panel's concealment contract (disabled -> 404) and avoids
        # leaking the request schema to unauthenticated probes (-> 401).
        await require_admin(request)
        try:
            raw_payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="invalid JSON body") from exc
        try:
            payload = AdminBroadcastRequest.model_validate(raw_payload)
        except ValidationError as exc:
            raise RequestValidationError(exc.errors(), body=raw_payload) from exc
        db_path = await ensure_db()
        result = await localdb.broadcast_announcement(
            db_path,
            title=payload.title,
            content=payload.content,
        )
        logger.info(
            "admin broadcast announcement id=%s recipients=%s",
            result["broadcast_id"],
            result["recipient_count"],
        )
        return {
            "ok": True,
            "broadcastId": result["broadcast_id"],
            "recipientCount": result["recipient_count"],
            "createdAt": result["created_at"],
        }

    @app.get("/api/admin/registration-requests")
    async def admin_registration_requests(request: Request) -> dict:
        await require_admin(request)
        db_path = await ensure_db()
        rows = await localdb.list_pending_registration_requests(db_path)
        return {
            "requests": [
                _registration_request_payload(row, admin_view=True) for row in rows
            ]
        }

    async def resolve_registration_request(
        request_id: int, request: Request, *, approve: bool
    ) -> dict:
        await require_admin(request)
        db_path = await ensure_db()
        try:
            if approve:
                row = await localdb.approve_registration_request(
                    db_path, request_id, token=localdb.new_user_token()
                )
            else:
                row = await localdb.reject_registration_request(db_path, request_id)
        except localdb.RegistrationRequestAlreadyResolved:
            raise HTTPException(
                status_code=409,
                detail=REGISTRATION_REQUEST_ALREADY_RESOLVED_MESSAGE,
            ) from None
        except nickname_policy.NicknamePolicyError:
            raise HTTPException(
                status_code=409,
                detail=nickname_policy.NICKNAME_UNAVAILABLE_MESSAGE,
            ) from None
        if row is None:
            raise HTTPException(status_code=404, detail="registration request not found")
        logger.info(
            "admin %s registration application id=%s",
            "approved" if approve else "rejected",
            request_id,
        )
        return {
            "ok": True,
            "registrationRequest": _registration_request_payload(
                row, admin_view=True
            ),
        }

    @app.post("/api/admin/registration-requests/{request_id}/approve")
    async def admin_approve_registration_request(
        request_id: int, request: Request
    ) -> dict:
        return await resolve_registration_request(request_id, request, approve=True)

    @app.post("/api/admin/registration-requests/{request_id}/reject")
    async def admin_reject_registration_request(
        request_id: int, request: Request
    ) -> dict:
        return await resolve_registration_request(request_id, request, approve=False)

    @app.get("/api/admin/users/{user_id}")
    async def admin_user(user_id: int, request: Request) -> dict:
        await require_admin(request)
        db_path = await ensure_db()
        detail = await admin.build_user_detail(
            db_path,
            user_id,
            analytics_timezone=app.state.settings.analytics_timezone,
        )
        if detail is None:
            raise HTTPException(status_code=404, detail="user not found")
        return detail

    @app.delete("/api/admin/users/{user_id}")
    async def admin_delete_user(
        user_id: int, request: Request, response: Response
    ) -> dict:
        await require_admin(request)
        db_path = await ensure_db()
        browser_user = await current_user(request)
        if not await localdb.delete_user(db_path, user_id):
            raise HTTPException(status_code=404, detail="user not found")
        # Admin authentication is independent from nickname identity.  When
        # both happen to belong to this browser, remove the now-invalid normal
        # user cookie while leaving the admin session intact.
        if browser_user is not None and browser_user["id"] == user_id:
            response.delete_cookie(COOKIE_NAME, path="/")
        logger.info("admin deleted user id=%s", user_id)
        return {"ok": True}

    @app.delete("/api/admin/users/{user_id}/avatar")
    async def admin_clear_user_avatar(user_id: int, request: Request) -> dict:
        """Moderation: drop one user's avatar without touching the account.

        Avatars are visible to anonymous visitors and there is no review
        queue, so without this the only remedy for an inappropriate image is
        deleting the whole account — which would also destroy that user's
        feedback history, topic weights and generated profile.
        """

        await require_admin(request)
        db_path = await ensure_db()
        if await localdb.admin_get_user(db_path, user_id) is None:
            raise HTTPException(status_code=404, detail="user not found")
        await localdb.delete_user_avatar(db_path, user_id)
        logger.info("admin cleared avatar for user id=%s", user_id)
        return {"ok": True}

    # ------------------------------------------------------------------
    # Source requests & personal sources (用户主动订阅信息源)
    # ------------------------------------------------------------------

    @app.post("/api/source-requests")
    async def submit_source_request(
        payload: SourceRequestCreate, request: Request
    ) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        # agent 同步完成 LLM 分析 + URL 校验 + 落库；两阶段各有 60s 上限。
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

    @app.get("/api/interests/mine")
    async def list_my_interest_subscriptions(request: Request) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        rows = await localdb.list_user_interest_subscriptions(db_path, user["id"])
        return {
            "interests": [_interest_subscription_payload(row) for row in rows]
        }

    @app.delete("/api/interests/mine/{subscription_id}")
    async def delete_my_interest_subscription(
        subscription_id: int, request: Request
    ) -> dict:
        db_path = await ensure_db()
        user = await require_user(request)
        removed = await localdb.remove_user_interest_subscription(
            db_path, user["id"], subscription_id
        )
        if not removed:
            raise HTTPException(status_code=404, detail="interest not found")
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
