# SPDX-License-Identifier: Apache-2.0
"""The values of a record's fields: what a caller may send, how two are compared, how one reads on a card.

Bank details never cross this server, in or out: a call that carries one is refused whole, an IBAN-shaped text in an
answer is masked (free comments are typed by people, who may type one).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, Final

from . import registry
from .errors import Refused
from .registry import FORBIDDEN

REDACTED: Final = "[redacted]"
_BANK_NAME = re.compile(
    r"iban|swift|bank|(^|[_ -])bic($|[_ -])|account[_ -]?(number|no|holder)|routing|sort[_ -]?code"
    r"|payment[_ -]?(detail|instruction)",
    re.IGNORECASE,
)
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?: ?[A-Za-z0-9]{4}){2,7}(?: ?[A-Za-z0-9]{1,3})?(?![A-Za-z0-9])")
#: The platform's idempotency key: an opaque hash, which may look like an IBAN.
OPAQUE: Final = frozenset({"action_key"})
MAX_TEXT: Final = 20_000


def _is_iban(found: re.Match[str]) -> bool:
    """15 to 34 letters and digits: a French VAT number (13) is not one."""
    return 15 <= len(found.group().replace(" ", "")) <= 34


def mask(text: str) -> str:
    return _IBAN.sub(lambda found: REDACTED if _is_iban(found) else found.group(), text)


def refuse_bank_details(value: Any, where: str = "arguments") -> None:
    """Refuse a call that carries a bank detail, by a field's name or by the shape of a text."""
    if isinstance(value, dict):
        for key, item in value.items():
            if _BANK_NAME.search(str(key)):
                raise Refused(f"{where}: `{key}` is a bank detail; this server never takes nor returns one")
            if not (where == "arguments" and key in OPAQUE):
                refuse_bank_details(item, f"{where}.{key}")
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            refuse_bank_details(item, f"{where}[{index}]")
    elif isinstance(value, str) and any(_is_iban(found) for found in _IBAN.finditer(value)):
        raise Refused(f"{where}: the text holds an IBAN-shaped value; this server never takes nor returns one")


def clean(value: Any) -> Any:
    """An answer without a forbidden name, at any depth, and without an IBAN-shaped text."""
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items() if not FORBIDDEN.search(str(key))}
    if isinstance(value, list):
        return [clean(item) for item in value]
    return mask(value) if isinstance(value, str) else value


def is_empty(value: Any) -> bool:
    if isinstance(value, dict):
        return all(is_empty(item) for item in value.values())
    return value is None or value == "" or value == []


def same(one: Any, other: Any) -> bool:
    """Whether two values say the same: `None`, `""` and `[]` are one, 5 and 5.0 too, line ends do not count."""
    if is_empty(one) and is_empty(other):
        return True
    if isinstance(one, bool) or isinstance(other, bool):
        return one is other
    if isinstance(one, int | float) and isinstance(other, int | float):
        return abs(one - other) < 1e-9
    if isinstance(one, str) and isinstance(other, str):
        return one.replace("\r\n", "\n").strip() == other.replace("\r\n", "\n").strip()
    if isinstance(one, dict) and isinstance(other, dict):
        return all(same(one.get(key), other.get(key)) for key in {*one, *other})
    if isinstance(one, list) and isinstance(other, list):
        return len(one) == len(other) and all(same(a, b) for a, b in zip(one, other, strict=True))
    return bool(one == other)


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and abs(value) < 1e12


def _day(value: Any) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _moment(value: Any) -> bool:
    if _day(value):
        return True
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:?\d{2}", value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _reason(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) <= {"typeOf", "detail"}
        and _whole(value.get("typeOf"))
        and isinstance(value.get("detail", ""), str)
    )


_EXPECTED: Final[dict[str, str]] = {
    registry.TEXT: "a text",
    registry.CODE: "a whole number, a code of get_dictionary",
    registry.INTEGER: "a whole number",
    registry.NUMBER: "a number",
    registry.BOOLEAN: "true or false",
    registry.DAY: 'a day YYYY-MM-DD, or "" to empty it',
    registry.START: 'a day YYYY-MM-DD, or "immediate"',
    registry.MOMENT: "a day YYYY-MM-DD or a moment YYYY-MM-DDTHH:MM:SS+HHMM",
    registry.WORDS: "a list of texts",
    registry.NUMBERS: "a list of numbers",
    registry.REASON: 'an object {"typeOf": a code, "detail": a text}',
}


def expected(kind: str) -> str:
    return _EXPECTED[kind]


_GOOD: Final[dict[str, Callable[[Any], bool]]] = {
    registry.TEXT: lambda value: isinstance(value, str) and len(value) <= MAX_TEXT,
    registry.CODE: _whole,
    registry.INTEGER: _whole,
    registry.NUMBER: _number,
    registry.BOOLEAN: lambda value: isinstance(value, bool),
    registry.DAY: lambda value: value == "" or _day(value),
    registry.START: lambda value: value == "immediate" or _day(value),
    registry.MOMENT: _moment,
    registry.WORDS: lambda value: isinstance(value, list) and all(isinstance(item, str) for item in value),
    registry.NUMBERS: lambda value: isinstance(value, list) and all(_number(item) for item in value),
    registry.REASON: _reason,
}


def check(name: str, kind: str, value: Any) -> None:
    """Refuse a value that is not of the field's kind."""
    if not _GOOD[kind](value):
        raise Refused(f"`{name}` must be {expected(kind)}")
