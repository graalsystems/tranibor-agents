# SPDX-License-Identifier: Apache-2.0
"""An Excel workbook as Markdown, read through Microsoft Graph's workbook API (`.../workbook/worksheets`).

Why this and nothing else: Graph answers a file's `/content` with a redirect to a pre-authenticated download URL
on another host (the tenant's `sharepoint.com`), and this server's egress is `graph.microsoft.com` alone. The
workbook API answers on Graph itself, as JSON, so it is the one kind of file whose content can be read without
widening egress. Nothing is downloaded and nothing is stored.

Bounded on every axis, whatever the workbook holds: at most `MAX_SHEETS` sheets, `MAX_ROWS` rows and `MAX_COLS`
columns of each, `MAX_CELL` characters of a cell, `MAX_TEXT` characters in all. What is left out is said in the text
itself, in a line in italics, so an agent never takes a clipped table for the whole.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from .errors import Failure
from .graph import Graph

MAX_SHEETS = 20
MAX_ROWS = 500
MAX_COLS = 30
MAX_CELL = 200
MAX_TEXT = 200_000
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_ADDRESS = re.compile(
    r"^(?:'(?:[^']|'')+'|[^!']+)!\$?([A-Z]{1,3})\$?([1-9][0-9]{0,6})(?::\$?([A-Z]{1,3})\$?([1-9][0-9]{0,6}))?$"
)


def column_number(letters: str) -> int:
    number = 0
    for letter in letters:
        number = number * 26 + (ord(letter) - 64)
    return number


def column_letters(number: int) -> str:
    letters = ""
    while number > 0:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def parse_address(address: str) -> tuple[int, int, int, int] | None:
    """`(first column, first row, last column, last row)` of `Sheet1!B2:D9` (a single cell is its own last)."""
    match = _ADDRESS.match(address)
    if match is None:
        return None
    c1, r1 = column_number(match.group(1)), int(match.group(2))
    c2 = column_number(match.group(3)) if match.group(3) else c1
    r2 = int(match.group(4)) if match.group(4) else r1
    return c1, r1, c2, r2


def cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = " ".join(str(value).split()).replace("|", "\\|")
    return text if len(text) <= MAX_CELL else text[: MAX_CELL - 1] + "…"


def table(rows: list[list[Any]]) -> str:
    width = max((len(row) for row in rows), default=0)
    if width == 0:
        return "_(empty)_"
    lines = []
    for index, row in enumerate(rows):
        lines.append("| " + " | ".join(cell(v) for v in [*row, *[None] * (width - len(row))]) + " |")
        if index == 0:
            lines.append("|" + " --- |" * width)
    return "\n".join(lines)


async def render(graph: Graph, token: str, drive_id: str, item_id: str) -> str:
    """The workbook as Markdown: a `##` heading per visible sheet, then its used range as a table."""
    base = f"/drives/{quote(drive_id, safe='')}/items/{quote(item_id, safe='')}/workbook/worksheets"
    listing = await graph.get(token, base, {"$select": "id,name,visibility"})
    sheets = [
        s
        for s in listing.get("value", [])
        if isinstance(s, dict) and isinstance(s.get("id"), str) and s.get("visibility", "Visible") == "Visible"
    ]
    out: list[str] = []
    size = 0
    for number, sheet in enumerate(sheets[:MAX_SHEETS], 1):
        block = await _sheet(graph, token, f"{base}/{quote(sheet['id'], safe='')}", str(sheet.get("name") or number))
        size += len(block)
        out.append(block)
        if size > MAX_TEXT:
            out.append(
                f"_(stopped after {number} of {len(sheets)} sheets: the text is capped at {MAX_TEXT} characters)_"
            )
            break
    else:
        if len(sheets) > MAX_SHEETS:
            out.append(f"_({len(sheets) - MAX_SHEETS} more sheets not shown: at most {MAX_SHEETS} are read)_")
    if not sheets:
        out.append("_(the workbook has no visible sheet)_")
    text = "\n\n".join(out)
    if len(text) > MAX_TEXT:
        note = f"\n\n_(the text is cut at {MAX_TEXT} characters)_"
        text = text[: MAX_TEXT - len(note)] + note
    return text


async def _sheet(graph: Graph, token: str, path: str, name: str) -> str:
    used = await graph.get(token, f"{path}/usedRange(valuesOnly=true)", {"$select": "address,rowCount,columnCount"})
    address = used.get("address")
    box = parse_address(address) if isinstance(address, str) else None
    if box is None:
        raise Failure("upstream_error", "Microsoft Graph answered a sheet range this server cannot read")
    c1, r1, c2, r2 = box
    rows, columns = r2 - r1 + 1, c2 - c1 + 1
    last_c, last_r = c1 + min(columns, MAX_COLS) - 1, r1 + min(rows, MAX_ROWS) - 1
    wanted = f"{column_letters(c1)}{r1}:{column_letters(last_c)}{last_r}"
    answer = await graph.get(token, f"{path}/range(address='{wanted}')", {"$select": "address,values"})
    values = answer.get("values")
    grid = [r for r in values if isinstance(r, list)] if isinstance(values, list) else []
    notes = []
    if rows > MAX_ROWS:
        notes.append(f"only the first {MAX_ROWS} of {rows} rows are shown")
    if columns > MAX_COLS:
        notes.append(f"only the first {MAX_COLS} of {columns} columns are shown")
    # What was left out comes before the table, so that the cut of a long text never takes it away.
    clipped = f"_({'; '.join(notes)})_\n\n" if notes else ""
    return f"## {cell(name) or 'Sheet'}\n\n{clipped}{table(grid)}"
