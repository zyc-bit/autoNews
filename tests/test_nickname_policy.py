from __future__ import annotations

import pytest

from autonews.nickname_policy import (
    NICKNAME_UNAVAILABLE_MESSAGE,
    NicknamePolicyError,
    ensure_nickname_allowed,
    is_nickname_blocked,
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

