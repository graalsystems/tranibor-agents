# SPDX-License-Identifier: Apache-2.0
"""A small PDF writer: lines of text in a fixed-width font, on landscape A4 pages. No dependency.

It writes what the month's recap needs and nothing more: one of PDF's standard fonts (Courier, so a plain-text table
stays aligned, encoded WinAnsi so French accents print), no image, no compression, and no date, so the same lines give
the same bytes. A character WinAnsi does not have prints as `?`.
"""

from __future__ import annotations

#: Landscape A4, in points.
WIDTH, HEIGHT = 842, 595
MARGIN = 36
FONT_SIZE = 8
LEADING = 10
LINES_PER_PAGE = (HEIGHT - 2 * MARGIN) // LEADING


def _escape(text: str) -> bytes:
    raw = text.encode("cp1252", errors="replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").replace(b"\r", b"")


def _page_stream(lines: list[str], footer: str) -> bytes:
    out = [b"BT", f"/F1 {FONT_SIZE} Tf".encode(), f"{LEADING} TL".encode(), f"{MARGIN} {HEIGHT - MARGIN} Td".encode()]
    for line in lines:
        out.append(b"(" + _escape(line) + b") Tj T*")
    out.append(b"ET")
    out.append(b"BT /F1 7 Tf " + f"{MARGIN} {MARGIN // 2} Td".encode() + b" (" + _escape(footer) + b") Tj ET")
    return b"\n".join(out)


def render(lines: list[str]) -> bytes:
    """A PDF holding `lines`, as many pages as they need, each page numbered."""
    pages = [lines[i : i + LINES_PER_PAGE] for i in range(0, len(lines), LINES_PER_PAGE)] or [[]]
    objects: list[bytes] = []
    # 1 catalog, 2 page tree, 3 font, then a page and its content per page.
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>")
    for index, page in enumerate(pages):
        stream = _page_stream(page, f"{index + 1}/{len(pages)}")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    body = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, content in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n".encode() + content + b"\nendobj\n"
    xref = len(body)
    body += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        body += f"{offset:010d} 00000 n \n".encode()
    body += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(body)


def text_of(document: bytes) -> list[str]:
    """The lines a document `render` wrote, for tests and checks (not a general PDF reader)."""
    import re

    found = re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj T\*", document)
    return [re.sub(rb"\\(.)", rb"\1", item).decode("cp1252") for item in found]
