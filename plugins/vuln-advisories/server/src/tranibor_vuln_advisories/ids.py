# SPDX-License-Identifier: Apache-2.0
"""What a vulnerability id and a product name may look like. Anything else is refused before a request is
built: an id ends up in a URL path, so only a strict shape is ever sent."""

from __future__ import annotations

import re

from .errors import Refused

CVE = re.compile(r"^CVE-\d{4}-\d{4,}$")
GHSA = re.compile(r"^GHSA(-[23456789cfghjmpqrvwx]{4}){3}$")
USN = re.compile(r"^USN-\d{1,6}-\d{1,3}$")
#: An OSV id: a database prefix, a dash, then the database's own id (PYSEC-2021-63, GO-2024-2631,
#: RUSTSEC-2024-0001, DLA-3530-1, OSV-2020-111, ALSA-2024:1234, UBUNTU-CVE-2024-6387...).
OSV = re.compile(r"^[A-Z][A-Z0-9]{1,15}-[A-Za-z0-9][A-Za-z0-9._:-]{0,46}$")
PRODUCT = re.compile(r"^[a-z0-9][a-z0-9._+-]{0,63}$")


def normalise_id(value: str) -> str:
    """The id in its canonical case (`CVE-…`, `GHSA-xxxx-…`), or `Refused` when it is no vulnerability id."""
    text = value.strip()
    upper = text.upper()
    if upper.startswith(("CVE-", "USN-")):
        if CVE.fullmatch(upper) or USN.fullmatch(upper):
            return upper
    elif upper.startswith("GHSA-"):
        candidate = "GHSA" + text[4:].lower()
        if GHSA.fullmatch(candidate):
            return candidate
    elif OSV.fullmatch(text) and len(text) <= 64:
        return text
    raise Refused(f"{clip_for_error(value)!r} is not a vulnerability id (CVE, GHSA, USN or an OSV id)")


def is_cve(value: str) -> bool:
    return bool(CVE.fullmatch(value))


def normalise_product(value: str) -> str:
    """An endoflife.date product name: lower case, a space becomes a dash."""
    text = "-".join(value.strip().lower().split())
    if not PRODUCT.fullmatch(text):
        raise Refused(f"{clip_for_error(value)!r} is not a product name (letters, digits, `.`, `_`, `+`, `-`)")
    return text


def clip_for_error(value: str) -> str:
    return value[:64]
