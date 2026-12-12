# SPDX-License-Identifier: Apache-2.0
"""The files the tests read, built here: a Word and a PowerPoint file with the writers that are dev dependencies
(`python-docx`, `python-pptx`), a PDF by hand (a PDF is plain text with a table of offsets), the damaged ones by
breaking those. Nothing is checked in as a binary."""

from __future__ import annotations

import io
import struct
import zipfile
import zlib

import docx
from docx.shared import Inches
from pptx import Presentation
from pptx.util import Inches as PptInches

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
PDF_MIME = "application/pdf"


def png() -> bytes:
    """A 1x1 PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
        + chunk(b"IEND", b"")
    )


def word(*, words: str = "marmalade") -> bytes:
    """A Word file: a title, a heading, a paragraph, a bulleted and a numbered item, a table and a picture."""
    document = docx.Document()
    document.add_heading("Quarterly review", 1)
    document.add_heading("Findings", 2)
    document.add_paragraph(f"The {words} project shipped on time & under budget.")
    document.add_paragraph("first point", style="List Bullet")
    document.add_paragraph("second step", style="List Number")
    grid = document.add_table(rows=2, cols=2)
    for row, values in enumerate((("Metric", "Value"), ("Revenue", "42"))):
        for column, value in enumerate(values):
            grid.cell(row, column).text = value
    document.add_picture(io.BytesIO(png()), width=Inches(1))
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def long_word(paragraphs: int) -> bytes:
    document = docx.Document()
    for number in range(paragraphs):
        document.add_paragraph(f"Paragraph {number}: " + "words " * 40)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def deck() -> bytes:
    """A PowerPoint file: a title slide, a bulleted slide with speaker notes, a slide with a table, an empty one."""
    presentation = Presentation()
    first = presentation.slides.add_slide(presentation.slide_layouts[0])
    first.shapes.title.text = "Roadmap kickoff"
    first.placeholders[1].text = "Presented by the platform team"
    second = presentation.slides.add_slide(presentation.slide_layouts[1])
    second.shapes.title.text = "Goals"
    second.placeholders[1].text_frame.text = "ship the pilot"
    second.placeholders[1].text_frame.add_paragraph().text = "train the teams"
    second.notes_slide.notes_text_frame.text = "Say the pilot twice."
    third = presentation.slides.add_slide(presentation.slide_layouts[5])
    third.shapes.title.text = "Numbers"
    shape = third.shapes.add_table(2, 2, PptInches(1), PptInches(2), PptInches(4), PptInches(1))
    for row, values in enumerate((("Quarter", "Sites"), ("Q1", "12"))):
        for column, value in enumerate(values):
            shape.table.cell(row, column).text = value
    presentation.slides.add_slide(presentation.slide_layouts[6])
    out = io.BytesIO()
    presentation.save(out)
    return out.getvalue()


def pdf(pages: list[str] | None, *, drawing_only: bool = False) -> bytes:
    """A PDF by hand, one text line a page (`pages`), or a page that draws a rectangle and holds no text."""
    texts = pages if pages is not None else [""]
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{3 + 2 * n} 0 R" for n in range(len(texts)))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(texts)} >>".encode())
    for n, text in enumerate(texts):
        content = 4 + 2 * n
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = b"0 0 100 100 re f" if drawing_only else f"BT /F1 14 Tf 72 700 Td ({escaped}) Tj ET".encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R "
            f"/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start)
    return bytes(out)


def zipped(parts: dict[str, bytes | str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return out.getvalue()
