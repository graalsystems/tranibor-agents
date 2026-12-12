# SPDX-License-Identifier: Apache-2.0
"""The CQL of Confluence's search, built from what an agent typed, safely.

CQL is a query language: `AND`, `OR`, `NOT`, parentheses, `field = value`, `~`, quotes and, inside a text search,
wildcards, fuzziness and the characters Lucene reserves all mean something. What an agent types is words to look
for, never a query. So:

- the words are reduced to letters, digits and underscores (every other character, quotes, backslashes, brackets,
  operators and control characters included, is a separator, never part of a word), and each word becomes a
  `text ~ "<word>"` of its own, joined to the rest by `AND`: the agent's words cannot close a string, add an operator,
  name a field or reach a wildcard. A word such as `AND` or `OR` is only a word. An identifier like `ABC-123` is
  searched as the two words `ABC` and `123`, which a page holding the identifier holds;
- every other value that goes into the query (a space key, a date) is built here from a value this server checked,
  and goes through `quote`, which escapes the backslash and the double quote, the two characters that end a CQL
  string, and removes control characters, so that no value can leave its string whatever it holds;
- the restrictions (the types, the space, the date) are joined to the words with `AND`: the agent's words cannot lift
  them.

Whatever the query says, Confluence still returns only what the person may see; this is about the query meaning what
was asked, not about rights.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from .errors import invalid
from .ids import check_space

MAX_WORDS = 30
MAX_WORD = 100
#: What a search may be restricted to. The profile has no argument for it: the tool searches `DEFAULT_TYPES`.
TYPES = ("page", "blogpost", "attachment")
DEFAULT_TYPES = ("page", "blogpost")
_NOT_A_WORD = re.compile(r"[\W]+", re.UNICODE)
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f" + chr(0x2028) + chr(0x2029) + "]")


def words(text: str) -> list[str]:
    """The words of `text`: runs of letters, digits and underscores, each clipped to `MAX_WORD` characters."""
    return [word[:MAX_WORD] for word in _NOT_A_WORD.split(text) if word]


def quote(value: str) -> str:
    """`value` as a CQL string literal: the backslash and the double quote escaped, control characters removed."""
    clean = _CONTROL.sub("", value)
    return '"' + clean.replace("\\", "\\\\").replace('"', '\\"') + '"'


def terms(text: str) -> str:
    found = words(text)
    if not found:
        raise invalid("the query holds no word to look for")
    if len(found) > MAX_WORDS:
        raise invalid(f"the query holds {len(found)} words; at most {MAX_WORDS} are searched")
    return " AND ".join(f"text ~ {quote(word)}" for word in found)


def kinds(types: tuple[str, ...]) -> str:
    unknown = [t for t in types if t not in TYPES]
    if not types or unknown:
        raise invalid(f"the types searched are among {', '.join(TYPES)}")
    return "type in (" + ", ".join(types) + ")"


def modified_since(moment: datetime) -> str:
    """`lastmodified >= "<day>"`: the day before `moment`'s, in UTC. CQL dates are days read in the searching
    person's time zone, which can lie a day either side of UTC, so the day is taken one early and the exact instant
    is checked on the results: a document is never lost to a time zone, only fetched and dropped."""
    day = (moment.astimezone(UTC) - timedelta(days=1)).date()
    return f"lastmodified >= {quote(day.isoformat())}"


def parse_moment(value: str) -> datetime:
    """An RFC 3339 date-time (a date alone is refused); naive times are refused too: say the zone."""
    try:
        moment = datetime.fromisoformat(value.strip())
    except ValueError:
        raise invalid("modified_after is not an RFC 3339 date-time (2026-01-31T09:00:00Z)") from None
    if "T" not in value.upper() or moment.tzinfo is None:
        raise invalid("modified_after is a date-time with its zone, for example 2026-01-31T09:00:00Z")
    return moment


def build(
    text: str,
    *,
    space: str | None = None,
    modified_after: datetime | None = None,
    types: tuple[str, ...] = DEFAULT_TYPES,
) -> str:
    parts = [kinds(types), terms(text)]
    if space is not None:
        parts.append(f"space = {quote(check_space(space))}")
    if modified_after is not None:
        parts.append(modified_since(modified_after))
    return " AND ".join(parts)
