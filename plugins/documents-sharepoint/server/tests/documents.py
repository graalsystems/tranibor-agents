# SPDX-License-Identifier: Apache-2.0
"""The files the tests read, built here: a Word and a PowerPoint file with the writers that are dev dependencies
(`python-docx`, `python-pptx`), a PDF by hand (a PDF is plain text with a table of offsets), the damaged ones by
breaking those. Nothing is checked in as a binary."""

# ruff: noqa: RUF001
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


# ---- files closer to what people write: structure, accents, columns, notes, scans --------------------------------

#: One run of text on a PDF page: where it starts (points from the page's lower left corner) and what it says.
Run = tuple[int, int, str]


def pdf_layout(pages: list[list[Run] | None]) -> bytes:
    """A PDF by hand with text placed where it is told (two columns, the cells of a table) in a WinAnsi-encoded font,
    so accents are the page's own; a page that is `None` is a scan: one image and no text, as a scanner makes it."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"  # object 3
    image_stream = b"\xff\xff\xff" * 4  # a 2x2 RGB picture
    image = (
        (
            b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceRGB /BitsPerComponent 8 "
            b"/Length %d >>\nstream\n" % len(image_stream)
        )
        + image_stream
        + b"\nendstream"
    )  # object 4
    objects += [font, image]
    kids: list[str] = []
    for page in pages:
        if page is None:
            content = b"q 612 0 0 792 0 0 cm /Im1 Do Q"
        else:
            runs = [f"BT /F1 12 Tf {x} {y} Td ({_pdf_text(text)}) Tj ET" for x, y, text in page]
            content = "\n".join(runs).encode("cp1252")
        number = len(objects) + 1
        kids.append(f"{number} 0 R")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {number + 1} 0 R "
            f"/Resources << /Font << /F1 3 0 R >> /XObject << /Im1 4 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    return _pdf_file(objects)


def _pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_file(objects: list[bytes]) -> bytes:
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


_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_FOOTNOTES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f"<w:footnotes {_W}>"
    '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
    '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
    '<w:footnote w:id="1"><w:p><w:r><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve"> {note}</w:t></w:r></w:p>'
    "</w:footnote></w:footnotes>"
)


def word_report(*, long_paragraph: str, footnote: str) -> bytes:
    """A French report as people write one: a title, four heading levels, accented text, a long paragraph, a bulleted
    list with a nested level, a numbered list, a table of figures, a footnote, a header and a footer."""
    document = docx.Document()
    document.add_heading("Rapport trimestriel", 0)
    document.add_heading("Résumé exécutif", 1)
    document.add_paragraph("Œuvres, garçon, naïveté, cœur, déjà vu : « guillemets », l’apostrophe, 5 € à Zürich.")
    document.add_heading("Éléments à vérifier", 2)
    document.add_paragraph("première puce", style="List Bullet")
    document.add_paragraph("puce imbriquée", style="List Bullet 2")
    document.add_paragraph("étape un", style="List Number")
    document.add_paragraph("étape deux", style="List Number")
    document.add_heading("Détail des comptes", 3)
    document.add_heading("Hypothèses", 4)
    document.add_paragraph(long_paragraph)
    grid = document.add_table(rows=3, cols=3)
    rows = (("Poste", "T3", "T4"), ("Café", "1 200,50 €", "1 340,00 €"), ("Thé | vert", "é", "ü"))
    for number, values in enumerate(rows):
        for column, value in enumerate(values):
            grid.cell(number, column).text = value
    note = document.add_paragraph("Une phrase qui renvoie à une note")
    note.add_run("​")  # the reference run is added below, in the XML
    document.sections[0].header.paragraphs[0].text = "EN-TÊTE confidentiel"
    document.sections[0].footer.paragraphs[0].text = "PIED de page 2026"
    out = io.BytesIO()
    document.save(out)
    with zipfile.ZipFile(io.BytesIO(out.getvalue())) as archive:
        parts: dict[str, bytes | str] = {name: archive.read(name) for name in archive.namelist()}
    body = bytes(parts["word/document.xml"]).decode()
    parts["word/document.xml"] = body.replace(
        "Une phrase qui renvoie à une note</w:t>",
        'Une phrase qui renvoie à une note</w:t></w:r><w:r><w:footnoteReference w:id="1"/>',
        1,
    )
    parts["word/footnotes.xml"] = _FOOTNOTES.format(note=footnote)
    relationships = bytes(parts["word/_rels/document.xml.rels"]).decode()
    parts["word/_rels/document.xml.rels"] = relationships.replace(
        "</Relationships>",
        '<Relationship Id="rIdFootnotes" Target="footnotes.xml" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes"/></Relationships>',
    )
    types = bytes(parts["[Content_Types].xml"]).decode()
    parts["[Content_Types].xml"] = types.replace(
        "</Types>",
        '<Override PartName="/word/footnotes.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/></Types>',
    )
    return zipped(parts)


def deck_report() -> bytes:
    """A French deck: a title slide, a slide whose bullets have three levels and speaker notes of two lines, a slide
    with a table of figures and a text box under it, and a slide with notes only."""
    presentation = Presentation()
    first = presentation.slides.add_slide(presentation.slide_layouts[0])
    first.shapes.title.text = "Stratégie 2027"
    first.placeholders[1].text = "Équipe Études & Développement"
    second = presentation.slides.add_slide(presentation.slide_layouts[1])
    second.shapes.title.text = "Priorités"
    frame = second.placeholders[1].text_frame
    frame.text = "Qualité"
    for level, text in ((1, "Tests automatisés"), (2, "Couverture à 80 %"), (0, "Délais")):
        paragraph = frame.add_paragraph()
        paragraph.text = text
        paragraph.level = level
    second.notes_slide.notes_text_frame.text = "Insister sur la qualité — c’est l’enjeu.\nDeuxième ligne de notes."
    third = presentation.slides.add_slide(presentation.slide_layouts[5])
    third.shapes.title.text = "Chiffres"
    shape = third.shapes.add_table(3, 3, PptInches(1), PptInches(2), PptInches(6), PptInches(2))
    figures = (("Région", "CA", "Évolution"), ("Île-de-France", "12,5 M€", "+8 %"), ("Occitanie", "7 M€", "−2 %"))
    for number, values in enumerate(figures):
        for column, value in enumerate(values):
            shape.table.cell(number, column).text = value
    third.shapes.add_textbox(
        PptInches(1), PptInches(5), PptInches(4), PptInches(1)
    ).text_frame.text = "Source : rapport interne"
    fourth = presentation.slides.add_slide(presentation.slide_layouts[6])
    fourth.notes_slide.notes_text_frame.text = "Seulement des notes, pas de texte sur la diapositive."
    out = io.BytesIO()
    presentation.save(out)
    return out.getvalue()


def pdf_report() -> bytes:
    """A French PDF of four pages: prose with accents; two columns (the left one is written first); a table of
    figures, a row at a time; and a scanned page, which is an image and no text."""
    prose = [(72, 700, "Rapport d'activité"), (72, 680, "Œuvres, garçon, naïveté, déjà vu, 5 € à Zürich (été).")]
    columns = [
        (72, 700, "Colonne gauche : début"),
        (72, 680, "Colonne gauche : suite"),
        (330, 700, "Colonne droite : début"),
        (330, 680, "Colonne droite : suite"),
    ]
    figures = [
        (72, 700, "Région"),
        (200, 700, "Chiffre"),
        (330, 700, "Évolution"),
        (72, 680, "Île-de-France"),
        (200, 680, "12,5 M€"),
        (330, 680, "+8 %"),
    ]
    return pdf_layout([prose, columns, figures, None])
