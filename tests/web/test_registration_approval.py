from __future__ import annotations

import asyncio
import sqlite3
from contextlib import asynccontextmanager

import httpx
import pytest

from autonews.db import localdb
from autonews.web import nickname_policy
from autonews.core.settings import load_project_settings
from autonews.web.webapi import (
    REGISTRATION_REJECTION_LIMIT_MESSAGE,
    REGISTRATION_REQUEST_ALREADY_RESOLVED_MESSAGE,
    create_app,
)


ADMIN_TOKEN = "registration-review-admin-token-0123456789"
USER_PASSWORD = "registration-user-password"


def _credentials(nickname: str) -> dict[str, str]:
    return {
        "nickname": nickname,
        "password": USER_PASSWORD,
        "passwordConfirmation": USER_PASSWORD,
    }


@pytest.fixture()
def settings(project_root):
    base = load_project_settings(project_root, require_openai_key=False)
    return base.model_copy(update={"admin_token": ADMIN_TOKEN})


@pytest.fixture()
def app(settings):
    return create_app(settings)


@asynccontextmanager
async def _client(app, ip: str = "127.0.0.1"):
    transport = httpx.ASGITransport(app=app, client=(ip, 12345))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        yield client


async def _admin_login(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/admin/session", json={"token": ADMIN_TOKEN})
    assert response.status_code == 200


async def test_pending_submission_is_idempotent_and_canonicalizes_peer_ip(
    app, settings
):
    async with _client(app, "::ffff:203.0.113.8") as applicant:
        responses = await asyncio.gather(
            *(
                applicant.post(
                    "/api/users",
                    json=_credentials("待审核同事"),
                    headers={"X-Forwarded-For": "198.51.100.99"},
                )
                for _ in range(8)
            )
        )
        assert (await applicant.get("/api/me")).status_code == 401

    assert {response.status_code for response in responses} == {202}
    request_ids = {
        response.json()["registrationRequest"]["id"] for response in responses
    }
    assert len(request_ids) == 1
    assert all("autonews_token" not in response.cookies for response in responses)
    assert (
        await localdb.get_user_by_nickname(
            settings.local_web_db_path, "待审核同事"
        )
        is None
    )

    async with _client(app) as operator:
        assert (
            await operator.get("/api/admin/registration-requests")
        ).status_code == 401
        await _admin_login(operator)
        queue = (await operator.get("/api/admin/registration-requests")).json()

    assert queue == {
        "requests": [
            {
                "id": request_ids.pop(),
                "nickname": "待审核同事",
                "ipAddress": "203.0.113.8",
                "status": "pending",
                "rejectionCount": 0,
                "createdAt": responses[0].json()["registrationRequest"]["createdAt"],
                "resolvedAt": None,
            }
        ]
    }


async def test_admin_approval_creates_login_without_exposing_token_and_is_one_shot(
    app, settings
):
    async with _client(app, "203.0.113.11") as applicant, _client(app) as operator:
        submitted = await applicant.post(
            "/api/users", json=_credentials("新入职同事")
        )
        request_id = submitted.json()["registrationRequest"]["id"]

        unauthenticated = await operator.post(
            f"/api/admin/registration-requests/{request_id}/approve"
        )
        assert unauthenticated.status_code == 401

        await _admin_login(operator)
        approved = await operator.post(
            f"/api/admin/registration-requests/{request_id}/approve"
        )
        assert approved.status_code == 200
        assert approved.json()["ok"] is True
        reviewed = approved.json()["registrationRequest"]
        assert reviewed["status"] == "approved"
        assert reviewed["resolvedAt"]
        assert reviewed["rejectionCount"] == 0
        assert "token" not in approved.text.casefold()
        assert (await operator.get("/api/admin/registration-requests")).json() == {
            "requests": []
        }

        repeated = await operator.post(
            f"/api/admin/registration-requests/{request_id}/approve"
        )
        opposite = await operator.post(
            f"/api/admin/registration-requests/{request_id}/reject"
        )
        for conflict in (repeated, opposite):
            assert conflict.status_code == 409
            assert conflict.json() == {
                "detail": REGISTRATION_REQUEST_ALREADY_RESOLVED_MESSAGE
            }

        login = await applicant.post(
            "/api/users", json=_credentials("新入职同事")
        )
        assert login.status_code == 200
        assert login.json()["user"]["nickname"] == "新入职同事"
        assert applicant.cookies.get("autonews_token")

    user = await localdb.get_user_by_nickname(
        settings.local_web_db_path, "新入职同事"
    )
    assert user is not None
    assert await localdb.delete_user(settings.local_web_db_path, user["id"])
    with sqlite3.connect(settings.local_web_db_path) as db:
        count = db.execute(
            "SELECT COUNT(*) FROM user_registration_requests WHERE id = ?",
            (request_id,),
        ).fetchone()[0]
    assert count == 0


async def test_three_rejections_block_only_new_non_allowlisted_applications(
    app, settings
):
    nicknames = ["申请甲", "申请乙", "申请丙", "已在队列的申请"]
    async with _client(app, "198.51.100.23") as applicant, _client(app) as operator:
        submitted = [
            await applicant.post("/api/users", json=_credentials(nickname))
            for nickname in nicknames
        ]
        assert [response.status_code for response in submitted] == [202] * 4
        request_ids = [
            response.json()["registrationRequest"]["id"] for response in submitted
        ]

        await _admin_login(operator)
        for rejection_count, request_id in enumerate(request_ids[:3], start=1):
            rejected = await operator.post(
                f"/api/admin/registration-requests/{request_id}/reject"
            )
            assert rejected.status_code == 200
            row = rejected.json()["registrationRequest"]
            assert row["status"] == "rejected"
            assert row["rejectionCount"] == rejection_count

        queue = (await operator.get("/api/admin/registration-requests")).json()
        assert len(queue["requests"]) == 1
        assert queue["requests"][0]["id"] == request_ids[3]
        assert queue["requests"][0]["rejectionCount"] == 3

        pending_retry = await applicant.post(
            "/api/users", json=_credentials("已在队列的申请")
        )
        assert pending_retry.status_code == 202
        assert (
            pending_retry.json()["registrationRequest"]["id"] == request_ids[3]
        )

        blocked = await applicant.post(
            "/api/users", json=_credentials("第四次之后的新申请")
        )
        assert blocked.status_code == 403
        assert blocked.json() == {"detail": REGISTRATION_REJECTION_LIMIT_MESSAGE}

        async with _client(app, "198.51.100.24") as other_ip:
            accepted_elsewhere = await other_ip.post(
                "/api/users", json=_credentials("另一个 IP 的申请")
            )
        assert accepted_elsewhere.status_code == 202

        # The ceiling affects only later applications. A request accepted
        # before the third rejection remains reviewable.
        approved = await operator.post(
            f"/api/admin/registration-requests/{request_ids[3]}/approve"
        )
        assert approved.status_code == 200
        existing_login = await applicant.post(
            "/api/users", json=_credentials("已在队列的申请")
        )
        assert existing_login.status_code == 200

        # The rejection ceiling does not lock out existing users or names that
        # are explicitly allowlisted.
        allowlisted = await applicant.post(
            "/api/users", json=_credentials("贺泽宇")
        )
        assert allowlisted.status_code == 200

    with sqlite3.connect(settings.local_web_db_path) as db:
        rejected_rows = db.execute(
            """
            SELECT nickname, ip_address
            FROM user_registration_requests
            WHERE status = 'rejected'
            ORDER BY id
            """
        ).fetchall()
    assert rejected_rows == [
        (localdb.REDACTED_REGISTRATION_NICKNAME, "198.51.100.23")
    ] * 3


async def test_concurrent_admin_decisions_have_exactly_one_winner(app, settings):
    async with (
        _client(app, "203.0.113.61") as applicant,
        _client(app, "203.0.113.62") as approving_operator,
        _client(app, "203.0.113.63") as rejecting_operator,
    ):
        submitted = await applicant.post(
            "/api/users", json=_credentials("并发审核申请")
        )
        request_id = submitted.json()["registrationRequest"]["id"]
        await _admin_login(approving_operator)
        await _admin_login(rejecting_operator)

        approved, rejected = await asyncio.gather(
            approving_operator.post(
                f"/api/admin/registration-requests/{request_id}/approve"
            ),
            rejecting_operator.post(
                f"/api/admin/registration-requests/{request_id}/reject"
            ),
        )

    assert sorted([approved.status_code, rejected.status_code]) == [200, 409]
    with sqlite3.connect(settings.local_web_db_path) as db:
        status = db.execute(
            "SELECT status FROM user_registration_requests WHERE id = ?",
            (request_id,),
        ).fetchone()[0]
        user_count = db.execute(
            "SELECT COUNT(*) FROM users WHERE nickname = '并发审核申请'"
        ).fetchone()[0]
    assert status in {"approved", "rejected"}
    assert user_count == (1 if status == "approved" else 0)


async def test_reserved_names_never_enter_queue_and_invalid_peer_is_rejected(app):
    async with _client(app, "203.0.113.31") as applicant, _client(app) as operator:
        reserved = await applicant.post(
            "/api/users", json=_credentials("张宇常")
        )
        assert reserved.status_code == 403
        assert reserved.json() == {
            "detail": nickname_policy.NICKNAME_UNAVAILABLE_MESSAGE
        }

        await _admin_login(operator)
        assert (await operator.get("/api/admin/registration-requests")).json() == {
            "requests": []
        }

    async with _client(app, "not-an-ip") as invalid_peer:
        invalid = await invalid_peer.post(
            "/api/users", json=_credentials("来源不明申请")
        )
    assert invalid.status_code == 400

    transport = httpx.ASGITransport(app=app, client=None)  # type: ignore[arg-type]
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as missing_peer:
        missing = await missing_peer.post(
            "/api/users", json=_credentials("无法识别来源的申请")
        )
    assert missing.status_code == 503


async def test_registration_review_endpoints_are_hidden_when_admin_is_disabled(
    project_root,
):
    settings = load_project_settings(project_root, require_openai_key=False)
    assert settings.admin_token is None
    app = create_app(settings)
    async with _client(app, "203.0.113.41") as client:
        submitted = await client.post(
            "/api/users", json=_credentials("等待隐藏后台审核")
        )
        request_id = submitted.json()["registrationRequest"]["id"]

        assert (
            await client.get("/api/admin/registration-requests")
        ).status_code == 404
        assert (
            await client.post(
                f"/api/admin/registration-requests/{request_id}/approve"
            )
        ).status_code == 404
        assert (
            await client.post(
                f"/api/admin/registration-requests/{request_id}/reject"
            )
        ).status_code == 404


async def test_allowlisted_first_registration_is_safe_under_concurrency(app):
    async with _client(app, "203.0.113.51") as first, _client(
        app, "203.0.113.52"
    ) as second:
        responses = await asyncio.gather(
            first.post("/api/users", json=_credentials("马振翔")),
            second.post("/api/users", json=_credentials("马振翔")),
        )

    assert [response.status_code for response in responses] == [200, 200]
    assert len({response.json()["user"]["id"] for response in responses}) == 1
