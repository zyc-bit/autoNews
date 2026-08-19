from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx
import pytest

from autonews.core.settings import load_project_settings
from autonews.db import localdb
from autonews.web.webapi import COOKIE_NAME, create_app


ADMIN_TOKEN = "site-notice-admin-token-0123456789"
DEFAULT_NOTICE = "欢迎来到HEICS前沿信息网站"
SITE_NOTICE_MAX_LENGTH = 5000


def _assert_timestamp(value: object) -> None:
    assert isinstance(value, str)
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None


def _assert_stored_notice(
    notice: dict[str, Any], *, content: str, revision: int
) -> None:
    assert set(notice) == {"content", "revision", "updated_at"}
    assert notice["content"] == content
    assert notice["revision"] == revision
    _assert_timestamp(notice["updated_at"])


def _assert_api_notice(
    notice: dict[str, Any], *, content: str, revision: int
) -> None:
    assert set(notice) == {"content", "revision", "updatedAt"}
    assert notice["content"] == content
    assert notice["revision"] == revision
    _assert_timestamp(notice["updatedAt"])


@pytest.fixture()
def base_settings(project_root):
    return load_project_settings(project_root, require_openai_key=False)


@pytest.fixture()
def settings(base_settings):
    return base_settings.model_copy(update={"admin_token": ADMIN_TOKEN})


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
async def make_client(app):
    clients: list[httpx.AsyncClient] = []

    async def factory(target=None) -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=target or app),
            base_url="http://testserver",
        )
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


@pytest.fixture()
async def client(make_client):
    return await make_client()


async def _admin_login(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/admin/session",
        json={"token": ADMIN_TOKEN},
    )
    assert response.status_code == 200


async def test_site_notice_default_is_seeded_with_first_revision(tmp_path):
    db_path = tmp_path / "web.sqlite3"

    await localdb.init_web_db(db_path)
    notice = await localdb.get_site_notice(db_path)

    _assert_stored_notice(notice, content=DEFAULT_NOTICE, revision=1)


async def test_site_notice_init_is_idempotent_and_preserves_custom_content(tmp_path):
    db_path = tmp_path / "web.sqlite3"
    updated = await localdb.update_site_notice(db_path, content="一条已配置的公告")
    _assert_stored_notice(updated, content="一条已配置的公告", revision=2)

    await localdb.init_web_db(db_path)
    await localdb.init_web_db(db_path)

    assert await localdb.get_site_notice(db_path) == updated


async def test_site_notice_revision_changes_only_when_normalized_content_changes(
    tmp_path,
):
    db_path = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db_path)

    changed = await localdb.update_site_notice(db_path, content="第一条公告")
    same = await localdb.update_site_notice(db_path, content="  第一条公告\n")
    changed_again = await localdb.update_site_notice(db_path, content="第二条公告")

    _assert_stored_notice(changed, content="第一条公告", revision=2)
    assert same == changed
    _assert_stored_notice(changed_again, content="第二条公告", revision=3)


@pytest.mark.parametrize("invalid_content", [" \n\t ", "x" * (SITE_NOTICE_MAX_LENGTH + 1)])
async def test_site_notice_rejects_invalid_content_without_changing_stored_value(
    tmp_path,
    invalid_content,
):
    db_path = tmp_path / "web.sqlite3"
    before = await localdb.update_site_notice(db_path, content="保留这条公告")

    with pytest.raises(ValueError):
        await localdb.update_site_notice(db_path, content=invalid_content)

    assert await localdb.get_site_notice(db_path) == before


async def test_site_notice_public_get_is_available_to_anonymous_visitors(client):
    response = await client.get("/api/site-notice")

    assert response.status_code == 200
    _assert_api_notice(response.json(), content=DEFAULT_NOTICE, revision=1)


async def test_site_notice_admin_put_is_hidden_or_unauthorized_before_validation(
    base_settings,
    client,
    make_client,
):
    disabled = await make_client(create_app(base_settings))

    disabled_response = await disabled.put("/api/admin/site-notice", json={})
    assert disabled_response.status_code == 404
    assert disabled_response.json() == {"detail": "not found"}

    unauthorized_response = await client.put("/api/admin/site-notice", json={})
    assert unauthorized_response.status_code == 401
    assert unauthorized_response.json() == {
        "detail": "admin authentication required"
    }


async def test_site_notice_admin_update_is_immediately_public_and_invalid_updates_do_not_replace_it(
    make_client,
):
    reader = await make_client()
    administrator = await make_client()
    initial = (await reader.get("/api/site-notice")).json()
    _assert_api_notice(initial, content=DEFAULT_NOTICE, revision=1)
    await _admin_login(administrator)

    update = await administrator.put(
        "/api/admin/site-notice",
        json={"content": "今日系统公告", "expectedRevision": 1},
    )
    assert update.status_code == 200
    _assert_api_notice(update.json(), content="今日系统公告", revision=2)
    assert update.json()["updatedAt"] != initial["updatedAt"]

    public = await reader.get("/api/site-notice")
    assert public.status_code == 200
    assert public.json() == update.json()

    for invalid_content in ("  ", "x" * (SITE_NOTICE_MAX_LENGTH + 1)):
        rejected = await administrator.put(
            "/api/admin/site-notice",
            json={"content": invalid_content, "expectedRevision": 2},
        )
        assert rejected.status_code == 422

    unchanged = await reader.get("/api/site-notice")
    assert unchanged.status_code == 200
    assert unchanged.json() == update.json()


async def test_site_notice_admin_update_rejects_ordinary_users(
    client,
    settings,
):
    user = await localdb.create_user(
        settings.local_web_db_path,
        "site-notice-reader",
        token="site-notice-reader-token",
    )
    client.cookies.set(COOKIE_NAME, user["token"])

    response = await client.put(
        "/api/admin/site-notice",
        json={"content": "普通用户不能发布", "expectedRevision": 1},
    )

    assert response.status_code == 401


async def test_site_notice_admin_update_rejects_stale_revision(
    client,
):
    await _admin_login(client)
    first = await client.put(
        "/api/admin/site-notice",
        json={"content": "另一位管理员已发布", "expectedRevision": 1},
    )
    assert first.status_code == 200

    # A lost success response can be retried safely with the old revision when
    # the desired content is already current; this is an intentional idempotent
    # exception to the stale-write check.
    idempotent_retry = await client.put(
        "/api/admin/site-notice",
        json={"content": "另一位管理员已发布", "expectedRevision": 1},
    )
    assert idempotent_retry.status_code == 200
    assert idempotent_retry.json() == first.json()

    stale = await client.put(
        "/api/admin/site-notice",
        json={"content": "旧页面尝试覆盖", "expectedRevision": 1},
    )
    assert stale.status_code == 409

    public = await client.get("/api/site-notice")
    assert public.status_code == 200
    assert public.json() == first.json()


@pytest.mark.parametrize("expected_revision", [None, True, "1", 1.0])
async def test_site_notice_admin_update_requires_a_strict_expected_revision(
    client,
    expected_revision,
):
    await _admin_login(client)
    body = {"content": "不能绕过版本校验"}
    if expected_revision is not None:
        body["expectedRevision"] = expected_revision

    rejected = await client.put("/api/admin/site-notice", json=body)
    assert rejected.status_code == 422

    public = await client.get("/api/site-notice")
    assert public.status_code == 200
    _assert_api_notice(public.json(), content=DEFAULT_NOTICE, revision=1)
