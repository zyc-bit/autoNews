"""Admission policy for user nicknames.

Nicknames are the identity key for the web application, so checks live here
independently of the HTTP layer.  One policy reserves a protected phonetic
identity, catching Chinese homophones plus punctuation/case/tone variants.
The separate exact-name allowlist controls only creation of new web accounts;
historical accounts outside that list can continue to log in.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable

from pypinyin import Style, lazy_pinyin, pinyin

BLOCKED_PHONETIC_FRAGMENT = "yuchang"
NICKNAME_UNAVAILABLE_MESSAGE = "该用户名不可用，请联系管理员"
REGISTRATION_RESTRICTED_MESSAGE = "用户名不在允许注册名单中，请联系管理员"

# New self-service registrations are restricted to this explicitly approved
# set.  Keep exact stored spellings here: accepting lookalike or compatibility
# variants while persisting the caller's original text could create two
# visually indistinguishable nickname identities.
REGISTRATION_NICKNAME_ALLOWLIST = frozenset(
    {
        "贺泽宇",
        "马振翔",
        "周元桢",
        "李恒杰",
        "杨振宇",
        "付蓉",
        "仇嘉伟",
    }
)

# Keep the literal entry explicit as a defence in depth.  The pinyin rule
# below is the broad rule and also covers the traditional-character spelling.
BLOCKED_EXACT_NICKNAMES = frozenset({"张宇常", "張宇常"})


class NicknamePolicyError(ValueError):
    """Raised when a nickname is reserved by the admission policy."""


class NicknameRegistrationError(NicknamePolicyError):
    """Raised when a new nickname is not approved for registration."""


def _normalise_text(value: str) -> str:
    """Apply compatibility/case/diacritic normalisation before transliteration."""

    # NFKC handles full-width and compatibility Latin forms.  NFKD followed by
    # dropping combining marks turns e.g. ``yǔ cháng`` into ``yu chang``.
    value = unicodedata.normalize("NFKC", value).casefold()
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _ascii_letters(value: str) -> str:
    """Return only ASCII letters, which are the alphabet used by pinyin keys."""

    return "".join(char for char in value if char.isascii() and char.isalpha()).lower()


def _keep_compact_pinyin(parts: Iterable[str]) -> str:
    return "".join(_ascii_letters(part) for part in parts)


def nickname_phonetic_key(nickname: str) -> str:
    """Return a compact, accent-insensitive pinyin key for ``nickname``.

    Non-Chinese characters are preserved by :mod:`pypinyin` and then reduced
    to ASCII letters.  Removing separators and digits here is intentional: it
    prevents simple obfuscations such as ``yu- chang`` or ``yu3chang2`` from
    bypassing the same-name rule.
    """

    if not isinstance(nickname, str):
        raise TypeError("nickname must be a string")
    normalized = _normalise_text(nickname)
    parts = lazy_pinyin(
        normalized,
        style=Style.NORMAL,
        errors=lambda value: list(value),
    )
    return _keep_compact_pinyin(parts)


def _has_target_pronunciation(nickname: str) -> bool:
    """Check default and alternate readings without expanding a large product.

    A few Chinese characters (notably ``长``) are polyphonic.  ``pypinyin``'s
    normal mode chooses one reading, which would let ``宇长`` evade a rule for
    ``宇常``.  The target is only seven letters long, so a small prefix-state
    matcher can test all readings while keeping at most seven states instead of
    materialising every possible transliteration of the nickname.
    """

    normalized = _normalise_text(nickname)
    readings = pinyin(
        normalized,
        style=Style.NORMAL,
        heteronym=True,
        errors=lambda value: list(value),
    )

    # Each state is a suffix of the text seen so far that is also a prefix of
    # the blocked fragment.  Empty strings represent no active partial match.
    states = {""}
    target = BLOCKED_PHONETIC_FRAGMENT
    for alternatives in readings:
        options = {_ascii_letters(option) for option in alternatives}
        if not options:
            options = {""}
        next_states: set[str] = set()
        for state in states:
            for option in options:
                candidate = state + option
                if target in candidate:
                    return True
                for length in range(min(len(target) - 1, len(candidate)), -1, -1):
                    suffix = candidate[-length:] if length else ""
                    if target.startswith(suffix):
                        next_states.add(suffix)
        states = next_states
    return False


def is_nickname_blocked(nickname: str) -> bool:
    """Return whether a nickname is reserved for the protected identity."""

    if not isinstance(nickname, str):
        raise TypeError("nickname must be a string")
    normalized = _normalise_text(nickname)
    if normalized in BLOCKED_EXACT_NICKNAMES:
        return True

    # The compact default key covers exact Chinese/Latin spellings and names
    # containing the target fragment (for example ``zhangyuchang``).  The
    # targeted alternate-reading pass additionally handles polyphonic forms.
    return (
        BLOCKED_PHONETIC_FRAGMENT in nickname_phonetic_key(nickname)
        or _has_target_pronunciation(nickname)
    )


def ensure_nickname_allowed(nickname: str) -> None:
    """Raise :class:`NicknamePolicyError` when ``nickname`` is reserved."""

    if is_nickname_blocked(nickname):
        raise NicknamePolicyError(NICKNAME_UNAVAILABLE_MESSAGE)


def is_registration_nickname_allowed(nickname: str) -> bool:
    """Return whether ``nickname`` may be used for a newly created account."""

    if not isinstance(nickname, str):
        raise TypeError("nickname must be a string")
    return nickname in REGISTRATION_NICKNAME_ALLOWLIST


def ensure_registration_nickname_allowed(nickname: str) -> None:
    """Validate both reserved-name and new-registration admission policies."""

    ensure_nickname_allowed(nickname)
    if not is_registration_nickname_allowed(nickname):
        raise NicknameRegistrationError(REGISTRATION_RESTRICTED_MESSAGE)
