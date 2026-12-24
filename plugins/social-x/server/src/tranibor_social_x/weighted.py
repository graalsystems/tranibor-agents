# SPDX-License-Identifier: Apache-2.0
"""A post's text as X counts it and as X gives it back.

X counts a post in weighted characters (docs.x.com, "Counting Characters"): most count 1, an emoji 2 whatever it is
made of, a CJK character 2, any link 23, and a bare domain such as `example.com` is a link too. The count is X's
own algorithm, twitter-text, in the Python port that page names; X's own conformance cases are in the tests. The port
knows the top-level domains of 2023: a link under a newer one counts its own characters here.

X does not give a text back as it was sent: each link is a `t.co` address (the original is in the post's `entities`),
and `&`, `<` and `>` are HTML entities. `readable` undoes both; `same` compares two texts whatever X did to the
scheme of their links and to their blanks.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import urlsplit

from twitter_text import extract_urls_with_indices, parse_tweet
from twitter_text.has_invalid_characters import has_invalid_characters

#: A name with more labels than this is no address; twitter-text's search for links takes seconds on a long one.
MOST_LABELS = 15


def _overdotted(text: str) -> bool:
    """`a.a.a.…` beyond `MOST_LABELS`: refused, and never given to twitter-text's regular expressions."""
    return any(part.count(".") > MOST_LABELS for word in text.split() for part in re.split(r"/|\.{2,}", word))


def length(text: str) -> int:
    return int(parse_tweet(text).weightedLength)


def invalid(text: str) -> bool:
    """X refuses a text with one of U+FFFE, U+FEFF and U+FFFF; this server refuses an endless dotted name too."""
    return bool(has_invalid_characters(text)) or _overdotted(text)


def _found(text: str) -> list[dict[str, Any]]:
    return [] if _overdotted(text) else list(extract_urls_with_indices(text))


def holds(text: str, url: str) -> bool:
    """`text` already has this link, as X finds links or as a word of its own."""
    return url in text.split() or any(found["url"] == url for found in _found(text))


def _entity_urls(entities: Any) -> list[dict[str, Any]]:
    urls = entities.get("urls") if isinstance(entities, dict) else None
    return [u for u in urls if isinstance(u, dict)] if isinstance(urls, list) else []


def readable(raw: dict[str, Any]) -> tuple[str, str | None]:
    """The text of a post as its author wrote it, and its last link. A post longer than 280 characters has its whole
    text in `note_tweet` (`note_post` in X's newest reference); `text` is then cut."""
    note = raw.get("note_tweet") or raw.get("note_post")
    whole = note if isinstance(note, dict) and isinstance(note.get("text"), str) else raw
    text = str(whole.get("text") or "")
    last = None
    for entity in _entity_urls(whole.get("entities")):
        short, written = entity.get("url"), entity.get("expanded_url")
        if isinstance(short, str) and short and isinstance(written, str) and written:
            text = text.replace(short, written)
            last = written
    # `&amp;` last: a text that says `&lt;` was escaped as `&amp;lt;`.
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"), last


def _key(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    out, last = [], 0
    for found in _found(text):
        start, end = found["indices"]
        url = str(found["url"])
        parts = urlsplit(url if re.match(r"https?://", url, re.I) else f"http://{url}")
        rest = parts.path.rstrip("/") + (f"?{parts.query}" if parts.query else "")
        out.append(text[last:start])
        out.append(parts.netloc.lower() + rest + (f"#{parts.fragment}" if parts.fragment else ""))
        last = end
    out.append(text[last:])
    return " ".join("".join(out).split())


def same(one: str, other: str) -> bool:
    return _key(one) == _key(other)
