# SPDX-License-Identifier: Apache-2.0
"""The query string of Microsoft Graph's search, built from what an agent typed, safely.

Graph's `queryString` is KQL: `AND`, `OR`, `NOT`, parentheses, `property:value`, quotes and wildcards all
mean something. What an agent types is words to look for, never a query: so every word is sent as a quoted
phrase of its own (`"annual" "report"`), with the quote characters and control characters taken out of it, and
nothing else the agent wrote is ever part of the syntax. The restrictions (a site, a date) are built here from
values this server checked (a URL Graph gave, a parsed date), never from the agent's text, and are joined to the
words with `AND`: the agent's words cannot lift them. Whatever the query says, Graph still trims what it
returns to what the person may see; this is about the query meaning what was asked, not about rights.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from .errors import invalid

MAX_WORDS = 30
MAX_WORD = 100
_QUOTES = dict.fromkeys(map(ord, '"“”„‟″«»\\'), None)
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f" + chr(0x2028) + chr(0x2029) + "]")


def words(text: str) -> list[str]:
    """The words of `text`: whitespace-separated, quotes, backslashes and control characters removed."""
    out: list[str] = []
    for raw in _CONTROL.sub(" ", text).split():
        word = raw.translate(_QUOTES)[:MAX_WORD]
        if word:
            out.append(word)
    return out


def phrases(text: str) -> str:
    found = words(text)
    if not found:
        raise invalid("the query holds no word to look for")
    if len(found) > MAX_WORDS:
        raise invalid(f"the query holds {len(found)} words; at most {MAX_WORDS} are searched")
    return "(" + " ".join(f'"{word}"' for word in found) + ")"


def under(site_url: str) -> str:
    """`path:"<url>"`, the documents under a site. The URL is one Graph gave: https, no space, no quote."""
    if not site_url.startswith("https://") or re.search(r"[\s\"\\\x00-\x1f\x7f]", site_url):
        raise invalid("the container has no usable address")
    return f'path:"{site_url}"'


def modified_since(moment: datetime) -> str:
    """`LastModifiedTime>=<day>`: the day of `moment` in UTC (KQL compares dates; the exact instant is checked on
    the results)."""
    return f"LastModifiedTime>={moment.astimezone(UTC):%Y-%m-%d}"


def parse_moment(value: str) -> datetime:
    """An RFC 3339 date-time (a date alone is refused); naive times are refused too: say the zone."""
    try:
        moment = datetime.fromisoformat(value.strip())
    except ValueError:
        raise invalid("modified_after is not an RFC 3339 date-time (2026-01-31T09:00:00Z)") from None
    if "T" not in value.upper() or moment.tzinfo is None:
        raise invalid("modified_after is a date-time with its zone, for example 2026-01-31T09:00:00Z")
    return moment


def build(text: str, *, site_url: str | None = None, modified_after: datetime | None = None) -> str:
    parts = [phrases(text)]
    if site_url is not None:
        parts.append(under(site_url))
    if modified_after is not None:
        parts.append(modified_since(modified_after))
    return " AND ".join(parts)
