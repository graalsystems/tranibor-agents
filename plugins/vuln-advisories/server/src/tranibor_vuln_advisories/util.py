# SPDX-License-Identifier: Apache-2.0
"""Text and time helpers: what another system wrote is clipped and stripped of control characters before it is
carried, and times are UTC to the second."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime

MAX_TEXT = 500
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clip(value: object, limit: int = MAX_TEXT) -> str:
    """Text from another system, made safe to carry: control characters out, length bounded."""
    text = _CONTROL.sub(" ", str(value or "")).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def first_paragraph(value: object, limit: int = MAX_TEXT) -> str:
    """The first paragraph of a description, on one line."""
    text = str(value or "").replace("\r", "").strip().split("\n\n")[0]
    return clip(" ".join(text.split()), limit)


def iso_time(value: object) -> str | None:
    """An RFC 3339 time or a naive UTC one (NVD writes those), as `YYYY-MM-DDTHH:MM:SSZ`."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    # Python 3.12 reads at most microseconds: OSV writes nanoseconds.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    parsed = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_date(value: object) -> date | None:
    """`YYYY-MM-DD` (or a time whose date part it is) as a date."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None
