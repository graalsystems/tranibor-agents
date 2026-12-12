# SPDX-License-Identifier: Apache-2.0
"""The ids this server hands out, and how it takes them back.

A document's `id` is `cf1.<b64>` where `<b64>` is the base64url, without padding, of `<kind>:<content id>`: `p`
for a page, `b` for a blog post, and Confluence's numeric content id (`p:123456`). Never the title, which changes,
nor the space, which a page can leave. It is opaque to an agent, free of any character a URL path treats specially,
the same for everyone who may see the page (it names the content, not the person) and stable across calls. An id
comes back from an agent, so it is an input like any other: it is decoded and checked against the characters
Confluence's own ids use before it goes anywhere near a URL, and a string that is not one is `invalid_arguments`.

A container's `id` is the space key, checked the same way (`ENG`, `~63a1b2c3d4e5`).
"""

from __future__ import annotations

import base64
import binascii
import re

from .errors import invalid

PREFIX = "cf1"
MAX_ID = 1000
KINDS = {"p": "page", "b": "blogpost"}
_CONTENT = re.compile(r"^[1-9][0-9]{0,18}$")
_SPACE = re.compile(r"^~?[A-Za-z0-9][A-Za-z0-9_-]{0,254}$")
_B64 = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def space_ok(value: str) -> bool:
    return bool(_SPACE.fullmatch(value))


def check_space(identifier: str) -> str:
    if not space_ok(identifier):
        raise invalid("that is not a container id this server issued (see list_containers)")
    return identifier


def encode(kind: str, content_id: str) -> str | None:
    """The `id` of a page (`page`) or a blog post (`blogpost`), or `None` when Confluence gave something this
    server would refuse to take back."""
    letter = next((k for k, v in KINDS.items() if v == kind), None)
    if letter is None or not _CONTENT.fullmatch(content_id):
        return None
    raw = f"{letter}:{content_id}".encode("ascii")
    return f"{PREFIX}.{base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')}"


def decode(identifier: str) -> tuple[str, str]:
    """`(kind, content id)`, `page` or `blogpost`; `invalid_arguments` for any id this server did not issue."""
    parts = identifier.split(".") if len(identifier) <= MAX_ID else []
    if len(parts) != 2 or parts[0] != PREFIX or not _B64.fullmatch(parts[1]):
        raise invalid("that is not an id this server issued")
    try:
        raw = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)).decode("ascii")
    except (binascii.Error, UnicodeDecodeError):
        raise invalid("that is not an id this server issued") from None
    letter, _, content_id = raw.partition(":")
    if letter not in KINDS or not _CONTENT.fullmatch(content_id):
        raise invalid("that is not an id this server issued")
    kind = KINDS[letter]
    if encode(kind, content_id) != identifier:  # one spelling a document: no padding, no other alphabet
        raise invalid("that is not an id this server issued")
    return kind, content_id
