# SPDX-License-Identifier: Apache-2.0
"""The values of a record's fields: what a caller may send, how two are compared, how one reads on a card.

Bank details never cross this server, in or out: a call that carries one is refused whole, an IBAN in an
answer is masked (free comments are typed by people, who may type one).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, Final

from ..errors import Refused
from . import registry
from .registry import FORBIDDEN, Kind, Rows

REDACTED: Final = "[redacted]"
_BANK_NAME = re.compile(
    r"iban|swift|bank|(^|[_ -])bic($|[_ -])|account[_ -]?(number|no|holder)|routing|sort[_ -]?code"
    r"|payment[_ -]?(detail|instruction)",
    re.IGNORECASE,
)
#: The length of an IBAN in each country that has one.
_LENGTHS: Final[dict[str, int]] = {
    country: length
    for length, countries in {
        15: "NO", 16: "BE", 18: "DK FI FK FO GL NL SD", 19: "MK SI", 20: "AT BA EE KZ LT LU MN XK", 21: "CH HR LI LV",
        22: "BG BH CR DE GB GE IE ME RS VA", 23: "AE GI IL IQ OM SO TL", 24: "AD CZ ES MD PK RO SA SE SK TN VG",
        25: "LY PT ST", 26: "IS TR", 27: "BI DJ FR GR IT MC MR SM", 28: "AL AZ BY CY DO GT HU LB NI PL SV",
        29: "BR EG PS QA UA", 30: "JO KW MU YE", 31: "MT SC", 32: "LC", 33: "RU",
    }.items()
    for country in countries.split()
}  # fmt: skip
#: Where one may begin: a country and two digits, then letters and digits with a few separators between them.
_IBAN = re.compile(r"(?=([A-Za-z]{2}\d{2}(?:[\W_]{0,3}[A-Za-z0-9]){11,29}))")
#: A French account number (RIB): bank, branch, account and a two-digit key.
_RIB = re.compile(
    r"(?<![A-Za-z0-9])(\d{5})[\s\u00a0\u202f\u00ad\u200b-\u200f\u2010-\u2015\u202a-\u202e\u2060-\u2064\ufeff.\-/]{0,3}(\d{5})[\s\u00a0\u202f\u00ad\u200b-\u200f\u2010-\u2015\u202a-\u202e\u2060-\u2064\ufeff.\-/]{0,3}"
    r"((?:[A-Za-z0-9][\s\u00a0\u202f\u00ad\u200b-\u200f\u2010-\u2015\u202a-\u202e\u2060-\u2064\ufeff.\-/]{0,2}){10}[A-Za-z0-9])[\s\u00a0\u202f\u00ad\u200b-\u200f\u2010-\u2015\u202a-\u202e\u2060-\u2064\ufeff.\-/]{0,3}(\d{2})(?![A-Za-z0-9])"
)
_RIB_LETTERS: Final = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "12345678912345678923456789")
_SEPARATORS = re.compile(r"[^A-Za-z0-9]")
#: The platform's idempotency key: an opaque hash, which may look like an IBAN.
#: A file's bytes in base64 may too, and mean nothing as a text.
OPAQUE: Final = frozenset({"action_key", "content_base64"})
MAX_TEXT: Final = 20_000
#: The most lines one field takes: a month of days, on several projects.
MAX_ROWS: Final = 400


def _ibans(text: str) -> list[tuple[int, int]]:
    """Where the IBANs of a text are: the length of its country and a check number that holds. A project code or a VAT
    number is not one."""
    out: list[tuple[int, int]] = []
    for found in _IBAN.finditer(text):
        written = found.group(1)
        length = _LENGTHS.get(written[:2].upper())
        if length is None or (out and found.start() < out[-1][1]):
            continue
        bare = _SEPARATORS.sub("", written)[:length].upper()
        if len(bare) < length or int("".join(str(int(c, 36)) for c in bare[4:] + bare[:4])) % 97 != 1:
            continue
        end = seen = 0
        while seen < length:
            seen += written[end].isascii() and written[end].isalnum()
            end += 1
        out.append((found.start(), found.start() + end))
    for found in _RIB.finditer(text):
        bank, branch, account, key = found.groups()
        number = int(_SEPARATORS.sub("", account).upper().translate(_RIB_LETTERS))
        if (89 * int(bank) + 15 * int(branch) + 3 * number + int(key)) % 97 == 0 and not any(
            start < found.end() and found.start() < end for start, end in out
        ):
            out.append(found.span())
    return sorted(out)


def mask(text: str) -> str:
    for start, end in reversed(_ibans(text)):
        text = text[:start] + REDACTED + text[end:]
    return text


def masked(value: Any) -> bool:
    """Whether a value a caller sends quotes what this server hid from them: written, it would replace the original."""
    if isinstance(value, dict):
        return any(masked(item) for item in value.values())
    if isinstance(value, list):
        return any(masked(item) for item in value)
    return isinstance(value, str) and REDACTED in value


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
    elif isinstance(value, str) and _ibans(value):
        raise Refused(f"{where}: the text holds an IBAN; this server never takes nor returns one")


def clean(value: Any, locked: re.Pattern[str] = FORBIDDEN) -> Any:
    """An answer without a locked name, at any depth, and without an IBAN."""
    if isinstance(value, dict):
        return {key: clean(item, locked) for key, item in value.items() if not locked.search(str(key))}
    if isinstance(value, list):
        return [clean(item, locked) for item in value]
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


def _place(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"reference", "name"}
        and _whole(value["reference"])
        and isinstance(value["name"], str)
    )


def _month(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value) is not None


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
    registry.MONTH: "a month YYYY-MM",
    registry.REFERENCE: "a whole number, the `reference` of the type",
    registry.LINK: 'an id, such as "12", or "" for none',
    registry.PLACE: 'an object {"reference": a whole number, "name": a text}',
}
_ONE_OF: Final = "one of "


def expected(kind: Kind) -> str:
    if isinstance(kind, Rows):
        keys = ", ".join(
            f'"{name}"{"" if name in kind.required else " (optional)"}: {expected(k)}' for name, k in kind.keys.items()
        )
        return f"{'an object' if kind.single else 'the whole list, of objects'} {{{keys}}}"
    return kind.replace("|", ", ") if kind.startswith(_ONE_OF) else _EXPECTED[kind]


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
    registry.MONTH: _month,
    registry.PLACE: _place,
    registry.REFERENCE: _whole,
    registry.LINK: lambda value: isinstance(value, str) and re.fullmatch(r"([1-9]\d{0,11})?", value) is not None,
}


def check(name: str, kind: Kind, value: Any) -> None:
    """Refuse a value that is not of the field's kind."""
    if isinstance(kind, Rows):
        _check_rows(name, kind, value)
    elif kind.startswith(_ONE_OF):
        if value not in kind.removeprefix(_ONE_OF).split("|"):
            raise Refused(f"`{name}` must be {expected(kind)}")
    elif not _GOOD[kind](value):
        raise Refused(f"`{name}` must be {expected(kind)}")


def _check_rows(name: str, kind: Rows, value: Any) -> None:
    if kind.single:
        rows = [(name, value)]
    elif isinstance(value, list) and len(value) <= MAX_ROWS:
        rows = [(f"{name}[{index}]", row) for index, row in enumerate(value)]
    else:
        raise Refused(f"`{name}` must be a list of at most {MAX_ROWS} objects")
    for where, row in rows:
        if not isinstance(row, dict):
            raise Refused(f"`{where}` must be {expected(kind)}")
        if unknown := sorted(set(row) - set(kind.keys)):
            raise Refused(f"`{where}` takes no {', '.join(unknown)}; its keys are {', '.join(kind.keys)}")
        # a line BoondManager holds may hold nothing there: `rows_complete` compares, once the record is read
        if (missing := [key for key in kind.required if row.get(key) is None]) and not row.get("id"):
            raise Refused(f"`{where}` needs {', '.join(missing)}")
        for key, item in row.items():
            if item is not None:
                check(f"{where}.{key}", kind.keys[key], item)


# ─────────────────────────── a field of rows, for a caller and for BoondManager ───────────────────────────


def _id_of(value: Any) -> str:
    """`{"id": "12"}` and `{"data": {"id": "12"}}` are `"12"`; `{"data": null}` is empty."""
    if not isinstance(value, dict):
        return ""
    held = value if value.get("id") else value.get("data")
    return str(held["id"]) if isinstance(held, dict) and held.get("id") else ""


def _row_read(kind: Rows, row: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, of in kind.keys.items():
        value = row.get(key) if isinstance(row, dict) else None
        if of == registry.REFERENCE:
            value = value.get("reference") if isinstance(value, dict) else value
        elif of == registry.LINK:
            value = _id_of(value)
        if not is_empty(value):
            out[key] = str(value) if key == "id" else value
    return out


def rows_read(kind: Rows, value: Any) -> Any:
    """What BoondManager answered, as a caller reads and writes it: `None` when there is nothing."""
    if kind.single:
        return _row_read(kind, value) or None if isinstance(value, dict) else None
    return [_row_read(kind, row) for row in value] if isinstance(value, list) else None


_TEXTS: Final = ("title", "description")


def _row_sent(kind: Rows, row: dict[str, Any], held: dict[str, Any]) -> dict[str, Any]:
    # A text of a held line this version does not serve is sent back too: BoondManager's OpenAPI hides those names.
    out: dict[str, Any] = {key: held[key] for key in (*kind.echo, *_TEXTS) if key in held and key not in kind.keys}
    out.update(kind.blank)
    for key, of in kind.keys.items():
        value = row.get(key)
        if of == registry.LINK:
            if value or key != "agency":  # BoondManager wants the others named even when there is none
                out[key] = {"id": value} if value else {"data": None}
        elif value is None:
            if key in kind.required and key in held:  # it holds nothing there, and wants to be told so
                out[key] = held[key]
        elif of == registry.REFERENCE:
            out[key] = {"reference": value}
        else:
            out[key] = value
    return out


def rows_sent(kind: Rows, value: Any, held: Any = None) -> Any:
    """What a caller wrote, as BoondManager takes it. `held` is the field as BoondManager answered it: a line sent back
    with its `id` keeps what it carries and this server does not serve."""
    if kind.single:
        return _row_sent(kind, value, held if isinstance(held, dict) else {})
    by_id = {str(row.get("id")): row for row in held or [] if isinstance(row, dict) and row.get("id")}
    return [_row_sent(kind, row, by_id.get(str(row.get("id")), {})) for row in value]


def rows_known(name: str, value: Any, current: Any) -> None:
    """Refuse a line whose `id` is not one the record holds, or is there twice."""
    held = {row.get("id") for row in current or [] if isinstance(row, dict)}
    seen: set[str] = set()
    for row in value if isinstance(value, list) else []:
        if line := row.get("id"):
            if line not in held or line in seen:
                raise Refused(
                    f"`{name}`: the line {line} is {'there twice' if line in seen else 'not one of this record'}; a "
                    "new line has no `id`"
                )
            seen.add(line)


def rows_complete(name: str, kind: Rows, value: Any, current: Any) -> None:
    """Refuse a held line sent back without a required value it holds."""
    held = {row["id"]: row for row in current or [] if isinstance(row, dict) and row.get("id")}
    for index, row in enumerate(value if isinstance(value, list) else []):
        old = held.get(row.get("id")) or {}
        if missing := [key for key in kind.required if row.get(key) is None and not is_empty(old.get(key))]:
            raise Refused(f"`{name}[{index}]` needs {', '.join(missing)}")


def rows_named(value: Any, current: Any) -> Any:
    """The lines a caller wrote, each that says what a held line says given that line's `id`: it is the same line, and
    sent as a new one it would lose its receipt."""
    if not isinstance(value, list) or not isinstance(current, list):
        return value
    taken = {row.get("id") for row in value}
    out: list[Any] = []
    for row in value:
        if not row.get("id"):
            for held in current:
                if held.get("id") and held["id"] not in taken and same({**held, "id": None}, row):
                    taken.add(held["id"])
                    row = {**row, "id": held["id"]}
                    break
        out.append(row)
    return out


def rows_kept(sent: Any, answered: Any) -> bool:
    """Whether BoondManager answered every key of every line it was sent, with its value; it may add others."""
    if isinstance(sent, dict):
        return isinstance(answered, dict) and all(same(item, answered.get(key)) for key, item in sent.items())
    if is_empty(sent):
        return is_empty(answered)
    return (
        isinstance(answered, list)
        and len(sent) == len(answered)
        and all(rows_kept(one, other) for one, other in zip(sent, answered, strict=True))
    )
