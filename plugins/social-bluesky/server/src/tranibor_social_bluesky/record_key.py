# SPDX-License-Identifier: Apache-2.0
"""The record key of a publication, derived from the platform's `action_key`.

Bluesky lets the writer choose a record's key, and keeps one record per key in an account's repository. A post's key
must be a TID (13 characters of base32-sortable: a 53-bit timestamp in microseconds and a 10-bit clock id). The key
here is a TID computed from a hash of the `action_key`: the same action always targets the same record, so a replay
finds the post it published instead of publishing a second one, on any process and after any restart. Its timestamp is
taken in 2023-2024, so it never sorts as a future post; Bluesky orders a feed by `createdAt`, not by the key.
"""

from __future__ import annotations

import hashlib
import re

ALPHABET = "234567abcdefghijklmnopqrstuvwxyz"
TID = re.compile(r"^[234567abcdefghij][234567abcdefghijklmnopqrstuvwxyz]{12}$")
_BASE_US = 1_672_531_200_000_000  # 2023-01-01T00:00:00Z
_SPAN_US = 63_072_000_000_000  # two years


def record_key(action_key: str) -> str:
    digest = int.from_bytes(hashlib.sha256(action_key.encode("utf-8")).digest(), "big")
    timestamp = _BASE_US + digest % _SPAN_US
    clock = (digest >> 128) & 0x3FF
    value = (timestamp << 10) | clock
    out = []
    for _ in range(13):
        out.append(ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(out))
