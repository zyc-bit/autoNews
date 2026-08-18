from __future__ import annotations

import pytest

from autonews.web.nickname_policy import (
    NICKNAME_UNAVAILABLE_MESSAGE,
    REGISTRATION_NICKNAME_ALLOWLIST,
    REGISTRATION_RESTRICTED_MESSAGE,
    NicknamePolicyError,
    NicknameRegistrationError,
    ensure_nickname_allowed,
    ensure_registration_nickname_allowed,
    is_nickname_blocked,
    is_registration_nickname_allowed,
    nickname_phonetic_key,
)


@pytest.mark.parametrize(
    "nickname",
    [
        "张宇常",
        "張宇常",
        "zhangyuchang",
        "ZHANG-YU_CHANG",
        "zhāng yǔ cháng",
        "ｚｈａｎｇｙｕｃｈａｎｇ",
        "𝕪𝕦𝕔𝕙𝕒𝕟𝕘",
        "宇常",
        "余昌",
        "雨畅",
        "禹昶",
        "张雨常",
        "yu常",
        "宇chang",
        "yu\u200bchang",
        "yu3chang2",
        # ``长`` may be pronounced chang in a name; the policy checks the
        # alternate reading as well as pypinyin's default reading.
        "宇长",
    ],
)
def test_reserved_nickname_variants_are_blocked(nickname: str):
    assert is_nickname_blocked(nickname)
    with pytest.raises(NicknamePolicyError, match=NICKNAME_UNAVAILABLE_MESSAGE):
        ensure_nickname_allowed(nickname)


@pytest.mark.parametrize(
    "nickname",
    [
        "张宇",
        "张常",
        "yucheng",
        "changyu",
        "yu",
        "chang",
        "张玉成",
        "Alice",
    ],
)
def test_unrelated_nicknames_are_allowed(nickname: str):
    assert not is_nickname_blocked(nickname)
    ensure_nickname_allowed(nickname)


def test_phonetic_key_is_compact_and_accent_insensitive():
    assert nickname_phonetic_key(" Zhang·Yǔ_常 ") == "zhangyuchang"


@pytest.mark.parametrize("nickname", sorted(REGISTRATION_NICKNAME_ALLOWLIST))
def test_explicit_registration_allowlist(nickname: str):
    assert is_registration_nickname_allowed(nickname)
    ensure_registration_nickname_allowed(nickname)


@pytest.mark.parametrize(
    "nickname",
    [
        "alice",
        "贺泽雨",
        "賀澤宇",
        "hezeyu",
        "贺 泽宇",
        "贺泽\u200b宇",
        " 贺泽宇 ",
    ],
)
def test_registration_allowlist_is_exact(nickname: str):
    assert not is_registration_nickname_allowed(nickname)
    with pytest.raises(
        NicknameRegistrationError, match=REGISTRATION_RESTRICTED_MESSAGE
    ):
        ensure_registration_nickname_allowed(nickname)
