"""Time parsing helpers."""

from __future__ import annotations

import re
from datetime import timedelta


def parse_duration(value: str) -> timedelta:
    """Parse compact durations such as `24h`, `7d`, or `90m`."""

    match = re.fullmatch(r"\s*(\d+)\s*([mhdw])\s*", value.lower())
    if not match:
        raise ValueError("Duration must look like 90m, 24h, 7d, or 2w.")
    amount = int(match.group(1))
    unit = match.group(2)
    if unit == "m":
        return timedelta(minutes=amount)
    if unit == "h":
        return timedelta(hours=amount)
    if unit == "d":
        return timedelta(days=amount)
    return timedelta(weeks=amount)
