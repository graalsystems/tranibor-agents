# SPDX-License-Identifier: Apache-2.0
"""The profile's rules that hold whatever the provider is (PROFILE.md of the `time-billing` plugin).

- No bank detail in or out: an argument named like one, at any depth, or any text shaped like an IBAN, is
  refused before anything runs; IBAN-shaped text in what is returned is masked.
- Opaque cursors over a computed listing: `next_cursor` is the only value `cursor` accepts.
- Amounts as text with two decimals, never floats.
- Writes keyed by the platform's `action_key`: the same key and call answer the first result, the same key
  with another call is `conflict`, a failed write is not remembered.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from .errors import Conflict, Refused

BANK_NAMES = re.compile(r"^(iban|bic|swift|bank.*|account_number|routing.*|sort_code|payment_details)$", re.IGNORECASE)
_IBAN_REGISTRY = (
    "AD24 AE23 AL28 AT20 AZ28 BA20 BE16 BG22 BH22 BR29 BY28 CH21 CR22 CY28 CZ24 DE22 DK18 DO28 EE20 EG29 "
    "ES24 FI18 FO18 FR27 GB22 GE22 GI23 GL18 GR27 GT28 HR21 HU28 IE22 IL23 IQ23 IS26 IT27 JO30 KW30 KZ20 "
    "LB28 LC32 LI21 LT20 LU20 LV21 MC27 MD24 ME22 MK19 MR27 MT31 MU30 NL18 NO15 PK24 PL28 PS29 PT25 QA29 "
    "RO24 RS22 SA24 SC31 SE24 SI19 SK24 SM27 ST25 SV28 TL23 TN24 TR26 UA29 VA22 VG24 XK20"
)
IBAN_LENGTHS = {entry[:2]: int(entry[2:]) for entry in _IBAN_REGISTRY.split()}
_IBAN_CANDIDATE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2})(\d{2})((?:[ -]?[A-Za-z0-9]){11,30})")
MASK = "[bank detail removed]"
CENT = Decimal("0.01")
KEYS_REMEMBERED = 1024


def _iban_spans(text: str) -> list[tuple[int, int]]:
    """Where `text` holds IBAN-shaped runs: a registered country code, two digits, and its country's length."""
    spans = []
    for match in _IBAN_CANDIDATE.finditer(text):
        length = IBAN_LENGTHS.get(match.group(1).upper())
        compact = re.sub(r"[ -]", "", match.group(0))
        if length is not None and len(compact) >= length:
            # Up to the character that completes the country's length, separators included.
            seen, end = 0, match.start()
            for index in range(match.start(), match.end()):
                if text[index] not in " -":
                    seen += 1
                if seen == length:
                    end = index + 1
                    break
            spans.append((match.start(), end))
    return spans


def refuse_bank_details(arguments: Any, path: str = "") -> None:
    """Refuses an argument named like a bank detail, or IBAN-shaped text, at any depth."""
    if isinstance(arguments, dict):
        for key, value in arguments.items():
            if BANK_NAMES.match(str(key)):
                raise Refused(f"`{path}{key}` is a bank detail: no tool of this profile takes one")
            refuse_bank_details(value, f"{path}{key}.")
    elif isinstance(arguments, list):
        for index, value in enumerate(arguments):
            refuse_bank_details(value, f"{path}{index}.")
    elif isinstance(arguments, str) and _iban_spans(arguments):
        raise Refused(f"`{path.rstrip('.') or 'an argument'}` carries a bank detail (an IBAN-shaped text)")


def mask(value: Any) -> Any:
    """`value` with every IBAN-shaped text replaced by MASK, at any depth."""
    if isinstance(value, dict):
        return {key: mask(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mask(item) for item in value]
    if isinstance(value, str):
        spans = _iban_spans(value)
        for start, end in reversed(spans):
            value = value[:start] + MASK + value[end:]
    return value


def money(value: Any) -> str:
    """A decimal as text with two decimals (half up); 0.00 for a value BoondManager leaves empty."""
    try:
        number = Decimal(str(value)) if value not in (None, "") else Decimal(0)
    except InvalidOperation:
        number = Decimal(0)
    return str(number.quantize(CENT, rounding=ROUND_HALF_UP))


def days(value: Any) -> str:
    try:
        number = Decimal(str(value)) if value not in (None, "") else Decimal(0)
    except InvalidOperation:
        number = Decimal(0)
    text = format(number.normalize(), "f")
    return text if "." not in text else text.rstrip("0").rstrip(".")


# ── Listings ─────────────────────────────────────────────────────────────────


def _encode(offset: int, query: str) -> str:
    return base64.urlsafe_b64encode(json.dumps([offset, query]).encode()).decode()


def page[T](rows: list[T], limit: int | None, cursor: str | None, query: dict[str, Any]) -> tuple[list[T], str | None]:
    """A page of an already computed listing. The cursor is bound to the query it was issued for."""
    size = 100 if limit is None else limit
    if not 1 <= size <= 100:
        raise Refused("`limit` is between 1 and 100")
    fingerprint = hashlib.sha256(json.dumps(query, sort_keys=True, default=str).encode()).hexdigest()[:16]
    offset = 0
    if cursor is not None:
        try:
            decoded = json.loads(base64.urlsafe_b64decode(cursor.encode()))
            offset, bound = int(decoded[0]), str(decoded[1])
        except (ValueError, TypeError, IndexError, KeyError) as error:
            raise Refused("`cursor` is not a `next_cursor` this server issued") from error
        if bound != fingerprint or offset < 0:
            raise Refused("`cursor` belongs to another listing: hand back `next_cursor` with the same filters")
    chunk = rows[offset : offset + size]
    following = offset + size
    return chunk, (_encode(following, fingerprint) if following < len(rows) else None)


# ── Idempotent writes ────────────────────────────────────────────────────────


class Writes:
    """What each `action_key` did, for the same key's replay. A failed write is not remembered."""

    def __init__(self) -> None:
        self._done: OrderedDict[str, tuple[str, dict[str, Any]]] = OrderedDict()

    async def run(
        self, tool: str, action_key: str | None, call: dict[str, Any], perform: Callable[[], Awaitable[dict[str, Any]]]
    ) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise Refused(f"`{tool}` is a write: it needs the platform's `action_key`, and writes nothing without one")
        signature = hashlib.sha256(json.dumps([tool, call], sort_keys=True, default=str).encode()).hexdigest()
        if action_key in self._done:
            done_signature, result = self._done[action_key]
            if done_signature != signature:
                raise Conflict("this `action_key` was already used for another call")
            return result
        result = await perform()
        self._done[action_key] = (signature, result)
        while len(self._done) > KEYS_REMEMBERED:
            self._done.popitem(last=False)
        return result
