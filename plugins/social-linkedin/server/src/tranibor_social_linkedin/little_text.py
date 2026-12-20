# SPDX-License-Identifier: Apache-2.0
"""LinkedIn's "little text" format, the format of a post's `commentary`.

LinkedIn reads a post's text as a small markup language: `{hashtag|\\#|word}` is a hashtag, `@[Name](urn)` a mention,
and the characters `\\ | { } @ [ ] ( ) < > # * _ ~` are reserved. A reserved character left bare is not shown as
written: LinkedIn may cut the post at it, silently. So every reserved character is escaped with a backslash, and a
`#word` the author wrote becomes LinkedIn's hashtag template, so that it is still a hashtag on the network. Nothing
else is a template: an agent cannot mention anyone.
"""

from __future__ import annotations

import re

RESERVED = frozenset("\\|{}@[]()<>#*_~")
#: A hashtag as people write it: `#` at the start or after a space or an opening punctuation, then a word.
_HASHTAG = re.compile(r"(?<![\w#])#(\w+)", re.UNICODE)
_TEMPLATE = re.compile(r"\{hashtag\|\\#\|((?:\\.|[^{}|\\])+)\}")
_ESCAPED = re.compile(r"\\(.)", re.S)


def _escape(text: str) -> str:
    return "".join(f"\\{char}" if char in RESERVED else char for char in text)


def to_little_text(text: str) -> str:
    """`text` as LinkedIn's commentary: reserved characters escaped, `#word` as a hashtag."""
    out: list[str] = []
    last = 0
    for match in _HASHTAG.finditer(text):
        out.append(_escape(text[last : match.start()]))
        out.append(f"{{hashtag|\\#|{_escape(match.group(1))}}}")
        last = match.end()
    out.append(_escape(text[last:]))
    return "".join(out)


def from_little_text(commentary: str) -> str:
    """A commentary as people read it: hashtags back to `#word`, escapes removed. Mentions keep their name only."""
    text = _TEMPLATE.sub(lambda m: "#" + _ESCAPED.sub(r"\1", m.group(1)), commentary)
    text = re.sub(r"@\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return _ESCAPED.sub(r"\1", text)
