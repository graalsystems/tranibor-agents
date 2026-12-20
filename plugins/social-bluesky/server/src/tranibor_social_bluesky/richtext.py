# SPDX-License-Identifier: Apache-2.0
"""A post's text as Bluesky reads it.

Bluesky counts a post in graphemes (what a reader sees as one character: an emoji with its modifiers is one), at most
300. Links and hashtags are not markup in the text: they are *facets*, ranges of the text's UTF-8 bytes that carry a
link or a tag. Without a facet, a link is plain text that cannot be clicked. Nothing else is a facet here: an agent
cannot mention anyone.
"""

from __future__ import annotations

import re
from typing import Any

import regex

MAX_GRAPHEMES = 300
MAX_TAG_GRAPHEMES = 64
_LINK = re.compile(r"https?://[^\s<>\"]+")
_TRAILING = ".,;:!?)]}'\""
_HASHTAG = re.compile(r"(?<![\w#])#(\w+)", re.UNICODE)


def graphemes(text: str) -> int:
    return len(regex.findall(r"\X", text))


def _bytes_at(text: str, index: int) -> int:
    return len(text[:index].encode("utf-8"))


def facets(text: str) -> list[dict[str, Any]]:
    """The link and hashtag facets of `text`, in byte offsets, in order."""
    found: list[tuple[int, int, dict[str, Any]]] = []
    for match in _LINK.finditer(text):
        uri = match.group(0).rstrip(_TRAILING)
        start = match.start()
        found.append((start, start + len(uri), {"$type": "app.bsky.richtext.facet#link", "uri": uri}))
    taken = [(s, e) for s, e, _ in found]
    for match in _HASHTAG.finditer(text):
        tag = match.group(1)
        if tag.isdigit() or graphemes(tag) > MAX_TAG_GRAPHEMES:
            continue
        if any(s <= match.start() < e for s, e in taken):
            continue  # a `#` inside a link is the link's
        found.append((match.start(), match.end(), {"$type": "app.bsky.richtext.facet#tag", "tag": tag}))
    found.sort(key=lambda f: f[0])
    return [
        {"index": {"byteStart": _bytes_at(text, s), "byteEnd": _bytes_at(text, e)}, "features": [feature]}
        for s, e, feature in found
    ]
