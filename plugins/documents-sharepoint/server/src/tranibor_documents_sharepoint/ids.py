# SPDX-License-Identifier: Apache-2.0
"""The ids this server hands out, and how it takes them back.

A document's `id` is `sp1.<drive id>.<item id>`, each part base64url without padding: opaque to an agent,
reversible here, free of any character a URL path treats specially. It is the same for every person who may
see the document (it names the item, not the person) and stable across calls. An id comes back from an
agent, so it is an input like any other: it is decoded and each part is checked against the characters
Graph's own ids use before it goes anywhere near a URL, and a string that is not one is `invalid_arguments`.

A container's `id` is Graph's site id (`<host>,<site collection guid>,<site guid>`), checked the same way.
"""

from __future__ import annotations

import base64
import binascii
import re

from .errors import invalid

PREFIX = "sp1"
MAX_ID = 1000
#: What Graph's drive and item ids are made of. No dot, slash, percent, space or query character: never a path
#: segment of its own (`.`, `..`), never a way out of the item's URL.
_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_!=-]{0,255}$")
_SITE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252},[0-9A-Fa-f-]{36},[0-9A-Fa-f-]{36}$")
_B64 = re.compile(r"^[A-Za-z0-9_-]{1,400}$")


def part_ok(value: str) -> bool:
    return bool(_PART.fullmatch(value))


def site_ok(value: str) -> bool:
    return bool(_SITE.fullmatch(value))


def _b64(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode("ascii")).decode("ascii").rstrip("=")


def _unb64(value: str) -> str:
    if not _B64.fullmatch(value):
        raise invalid("that is not an id this server issued")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode("ascii")
    except (binascii.Error, UnicodeDecodeError):
        raise invalid("that is not an id this server issued") from None


def encode(drive_id: str, item_id: str) -> str | None:
    """The `id` of a driveItem, or `None` when Graph gave an id this server would refuse to take back."""
    if not (part_ok(drive_id) and part_ok(item_id)):
        return None
    return f"{PREFIX}.{_b64(drive_id)}.{_b64(item_id)}"


def decode(identifier: str) -> tuple[str, str]:
    """`(drive id, item id)` of an id this server issued; `invalid_arguments` for anything else."""
    parts = identifier.split(".") if len(identifier) <= MAX_ID else []
    if len(parts) != 3 or parts[0] != PREFIX:
        raise invalid("that is not an id this server issued")
    drive_id, item_id = _unb64(parts[1]), _unb64(parts[2])
    if not (part_ok(drive_id) and part_ok(item_id)):
        raise invalid("that is not an id this server issued")
    return drive_id, item_id


def check_site(identifier: str) -> str:
    if not site_ok(identifier):
        raise invalid("that is not a container id this server issued (see list_containers)")
    return identifier
