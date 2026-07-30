"""Shared outbound HTTP client identity.

Some otherwise public news sites reject the default ``python-httpx`` user
agent. Keeping one browser-like identity across live validation, subscription
checks, and actual collection prevents validation from disagreeing with the
daily fetch path solely because of request headers.
"""

from __future__ import annotations

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
DEFAULT_HTTP_HEADERS = {"User-Agent": DEFAULT_USER_AGENT}


__all__ = ["DEFAULT_HTTP_HEADERS", "DEFAULT_USER_AGENT"]
