"""Password hashing primitives for ordinary user accounts.

Passwords are never encrypted or stored directly.  ``argon2-cffi`` emits a
self-describing Argon2id string containing the algorithm parameters and a
fresh random salt, which lets future releases raise the work factor without a
schema change.  Hashing and verification are deliberately dispatched to a
worker thread because both operations are CPU- and memory-intensive.
"""

from __future__ import annotations

import asyncio

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128

# OWASP's minimum Argon2id profile: 19 MiB, two iterations, one lane.  Keeping
# parallelism at one also avoids a burst of concurrent intranet logins
# multiplying the server's thread usage.
_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=19 * 1024,
    parallelism=1,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


def _hash_password(password: str) -> str:
    return _HASHER.hash(password)


async def hash_password(password: str) -> str:
    """Return a salted Argon2id hash without blocking the event loop."""

    return await asyncio.to_thread(_hash_password, password)


def _verify_password(password: str, encoded_hash: str) -> bool:
    try:
        return _HASHER.verify(encoded_hash, password)
    except (InvalidHashError, VerificationError, VerifyMismatchError):
        # A malformed/corrupt database value must fail closed, not turn a
        # login attempt into a 500 response.
        return False


async def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a password in constant-work Argon2 code off the event loop."""

    return await asyncio.to_thread(_verify_password, password, encoded_hash)
