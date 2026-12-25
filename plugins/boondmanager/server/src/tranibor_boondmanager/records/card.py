# SPDX-License-Identifier: Apache-2.0
"""The approval card: what a write would do, in lines a person can read whole.

The platform shows twenty lines of a card and five hundred characters of each, then cuts without a word. A person must
not approve what they were not shown: everything a write does is laid out in lines that fit, and a write that does not
fit is refused, before the card and before the write alike. That last check reads nothing but the call itself, so both
answer the same.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final

from ..errors import Refused
from .registry import Rows
from .values import is_empty, same

#: The characters of a line, under the platform's five hundred.
LINE: Final = 480
#: The lines each kind of write may fill, out of twenty: the platform's own and the arguments take the others.
ROOM: Final = 13
ROOM_DECISION: Final = 8
ROOM_FLAG: Final = 10
#: Characters kept around what changes in a long text.
_AROUND: Final = 40
_LONG: Final = 240

Entry = tuple[str, str]


def plain(text: str) -> str:
    """On one line, and without the mark that begins an entry: a value cannot pass for another entry."""
    return " ".join(text.split()).replace("•", "·")


def _parts(text: str) -> list[str]:
    parts: list[str] = []
    while len(text) > LINE:
        cut = text.rfind(" ", LINE // 2, LINE + 1)
        cut = cut if cut > 0 else LINE
        parts.append(text[:cut])
        text = text[cut:].lstrip()
    return [*parts, text]


def _named(name: str, parts: list[str]) -> dict[str, str]:
    return {name if len(parts) == 1 else f"{name} {n}": part for n, part in enumerate(parts, 1)}


def packed(name: str, texts: Iterable[str]) -> dict[str, str]:
    """Several entries to a line, as many lines as it takes."""
    lines: list[str] = []
    for text in texts:
        entry = f"• {plain(text)}"
        if lines and len(lines[-1]) + 1 + len(entry) <= LINE:
            lines[-1] += f"\n{entry}"
        else:
            lines.extend(_parts(entry))
    return _named(name, lines)


def laid(entries: Iterable[Entry], room: int) -> dict[str, str]:
    """A line for each entry when there is room, several to a line otherwise."""
    listed = list(entries)
    out: dict[str, str] = {}
    for name, text in listed:
        out.update(_named(name, _parts(plain(text))))
    return out if len(out) <= room else packed("fields", (f"{name}: {text}" for name, text in listed))


def fits(lines: dict[str, str], room: int, what: str) -> dict[str, str]:
    if len(lines) > room:
        raise Refused(
            f"the approval card has room for {room} lines of {LINE} characters and this fills {len(lines)}: the person "
            "would approve what they cannot read. "
            f"Propose {what}"
        )
    return lines


def arrow(old: str, new: str) -> str:
    """`old → new`; of a long text, only what changes, with a few words around."""
    was, wanted = old, new
    old, new = plain(old), plain(new)
    if old == new and was.split() != wanted.split():
        return f"{new} (only its bullets change)"
    if old == new:
        return f"{new} (only its spaces and line ends change)"
    if len(old) + len(new) <= _LONG:
        return f"{old} → {new}"
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    end = 0
    while end < min(len(old), len(new)) - start and old[-1 - end] == new[-1 - end]:
        end += 1
    # whole words, or `word20[0 word20 → (nothing)]1` is what a person has to read
    start = old.rfind(" ", 0, start) + 1
    tail = old.find(" ", len(old) - end)
    end = len(old) - tail if end and tail >= 0 else 0
    before, after = old[:start], old[len(old) - end :]
    if len(before) + len(after) <= 2 * _AROUND:
        return f"{old} → {new}"
    left = f"…{before[-_AROUND:]}" if len(before) > _AROUND else before
    right = f"{after[:_AROUND]}…" if len(after) > _AROUND else after
    gone, come = old[start : len(old) - end], new[start : len(new) - end]
    return f"{left}[{gone or '(nothing)'} → {come or '(nothing)'}]{right} (the rest of the text stays)"


def in_words(value: Any) -> str:
    if isinstance(value, dict):
        return ", ".join(f"{key} {in_words(item)}" for key, item in value.items() if key != "id" and not is_empty(item))
    if isinstance(value, list):
        return (" + " if any(isinstance(item, dict) for item in value) else ", ").join(in_words(item) for item in value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _new_line(kind: Rows, row: dict[str, Any]) -> str:
    """A line that comes, and what it is sent without: an invoice line may have no tax, and not by mistake."""
    unsaid = [name for name, blank in kind.blank.items() if blank != "" and is_empty(row.get(name))]
    return ", ".join([in_words(row), *(f"{name} (none)" for name in unsaid)])


def lines_of(kind: Rows, was: list[Any], wanted: list[Any]) -> str:
    """What becomes of a list of lines, whole: those that change and in what, those that go, those that come."""
    held = {row["id"]: row for row in was if isinstance(row, dict) and row.get("id")}
    kept = [row["id"] for row in wanted if row.get("id") in held]
    told: list[str] = []
    for row in wanted:
        old = held.get(row.get("id"))
        if old is None or same(old, row):
            continue
        keys = [key for key in kind.keys if key != "id" and not same(old.get(key), row.get(key))]
        changes = ", ".join(f"{key} {arrow(_or_none(old.get(key)), _or_none(row.get(key)))}" for key in keys)
        told.append(f"changes the line ({_begun(old)}): {changes}")
    old_lines = [in_words(row) for row in was if row.get("id") not in kept]
    new_rows = [row for row in wanted if row.get("id") not in held]
    for row in list(new_rows):  # lines without an id: the same words are the same line
        if in_words(row) in old_lines:
            old_lines.remove(in_words(row))
            new_rows.remove(row)
    told += [f"removes ({_begun(line)})" for line in old_lines]
    told += [f"adds ({_new_line(kind, row)})" for row in new_rows]
    if kept != [record_id for record_id in held if record_id in kept] or not told:
        told.append("the order of the lines changes")
    return f"{len(was)} → {len(wanted)} lines; " + "; ".join(told)


def all_lines(kind: Rows, rows: list[Any]) -> str:
    """The lines of a new record."""
    return f"{len(rows)} lines; " + "; ".join(f"({_new_line(kind, row)})" for row in rows)


def _begun(row: Any) -> str:
    """A line that is there already, by how it begins when it is long: whole, it could leave no room for the change."""
    text = plain(in_words(row))
    return text if len(text) <= _LONG else f"{text[:_LONG]}… and {len(text) - _LONG} more characters"


def _or_none(value: Any) -> str:
    return "(none)" if is_empty(value) else in_words(value)
