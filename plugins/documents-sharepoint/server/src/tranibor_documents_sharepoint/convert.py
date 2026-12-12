# SPDX-License-Identifier: Apache-2.0
"""A downloaded file as Markdown, in this process: Word, PowerPoint, PDF (its text layer), text, Markdown, CSV, HTML.

Nothing here touches the network and nothing is kept: bytes in, text out. Every converter is defensive, because
the file is whatever a person put in SharePoint, and a corrupt, hostile or odd one is an answer, never a traceback:

- a file the converter cannot parse is `Corrupt`, a PDF with a password `Protected`, a PDF with no text to
  extract `NoText` (this server does no OCR), and something that would not fit in memory or time `TooBig`; the
  caller turns each into a typed `Failure`;
- an Office file is a zip: its entries and their declared unpacked size are bounded before anything reads it (a
  zip bomb is `TooBig`), and every XML part this module parses itself (a `.pptx`) goes through `defusedxml`;
- the output is bounded like a workbook's: at most `MAX_TEXT` characters, and what was left out is said in the
  text itself, in a line in italics, so an agent never takes a clipped text for the whole;
- images are never read (a Word file's pictures are dropped, not embedded), links keep only `http(s)` and `mailto`
  addresses, and scripts, styles and forms of an HTML file are removed.

No OCR, no macros, no embedded objects, no revision history: the text a person would copy out of the file.
"""

from __future__ import annotations

import csv
import io
import logging
import posixpath
import re
import time
import zipfile
from collections.abc import Callable
from typing import Any

import mammoth
import markdownify
from bs4 import BeautifulSoup, Tag
from defusedxml import ElementTree as SafeXml
from pypdf import PdfReader

from .workbook import MAX_COLS, MAX_ROWS, MAX_TEXT, table

# pypdf warns, in its own logger, about what it finds in a file (and sometimes quotes it).
logging.getLogger("pypdf").setLevel(logging.CRITICAL)

MAX_ZIP_ENTRIES = 10_000
MAX_UNPACKED = 128 * 1024 * 1024
MAX_XML_PART = 48 * 1024 * 1024
MAX_HTML = 12 * 1024 * 1024
MAX_PAGES = 400
MAX_SLIDES = 500
#: The longest a conversion runs before it keeps what it has and says so (a PDF is read page by page).
BUDGET_S = 30.0

#: The extensions this module reads, and the media types that stand for them when a file's name is not telling.
EXTENSIONS = ("docx", "pptx", "pdf", "txt", "md", "csv", "html")
_ALIASES = {"htm": "html", "markdown": "md", "text": "txt"}
_MIMES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/pdf": "pdf",
    "text/plain": "txt",
    "text/markdown": "md",
    "text/csv": "csv",
    "text/html": "html",
}
LEGACY = ("doc", "dot", "xls", "xlt", "ppt", "pps", "pot", "rtf", "odt", "ods", "odp", "pages", "key", "numbers")

_BLANK_LINES = re.compile(r"\n{3,}")
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SAFE_LINK = re.compile(r"^(https?://|mailto:)", re.IGNORECASE)
_DROPPED = ("script", "style", "head", "noscript", "template", "iframe", "object", "embed", "svg", "form", "canvas")
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class Unreadable(Exception):
    """What a converter could not do; the caller words it for the person, with the file's name and address."""


class Corrupt(Unreadable):
    """The file is not what its name says, or is damaged."""


class Protected(Unreadable):
    """The file needs a password."""


class NoText(Unreadable):
    """A PDF with no text layer."""


class TooBig(Unreadable):
    """The file unpacks, or converts, to more than this server holds."""


def extension_of(name: str, mime: str | None) -> str | None:
    """The kind of file by its name's extension, else by its media type; `None` when this module reads neither.
    A legacy binary format (`.doc`, `.xls`, `.ppt`) is never rescued by a media type."""
    suffix = posixpath.splitext(name.lower())[1].lstrip(".")
    suffix = _ALIASES.get(suffix, suffix)
    if suffix in EXTENSIONS:
        return suffix
    if suffix in LEGACY:
        return None
    return _MIMES.get((mime or "").split(";")[0].strip().lower())


def to_markdown(extension: str, data: bytes) -> str:
    """`data` as Markdown, at most `MAX_TEXT` characters; one of `Unreadable` for what cannot be."""
    converter = _CONVERTERS.get(extension)
    if converter is None:
        raise Corrupt(f"no converter for .{extension}")
    try:
        text = converter(data)
    except Unreadable:
        raise
    except RecursionError:
        raise TooBig("the document is nested more deeply than this server reads") from None
    except MemoryError:
        raise TooBig("the document is too large to convert here") from None
    except Exception as error:
        # A parser's own errors are many and not ours to list; none of them carries an answer for the person.
        raise Corrupt(type(error).__name__) from None
    return cap(text)


def cap(text: str) -> str:
    text = _BLANK_LINES.sub("\n\n", text).strip()
    if len(text) <= MAX_TEXT:
        return text
    note = f"\n\n_(the text is cut at {MAX_TEXT} characters)_"
    return text[: MAX_TEXT - len(note)] + note


# ---- text, Markdown, CSV ------------------------------------------------------------------------------------


def decode(data: bytes) -> str:
    """Text from bytes of an unknown encoding: UTF-8 (with or without a BOM), UTF-16 with a BOM, else Windows-1252.
    Binary content is `Corrupt`; control characters other than a line break and a tab are dropped."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    else:
        if b"\x00" in data[:8192]:
            raise Corrupt("the file holds binary data, not text")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    return _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).lstrip("\ufeff")


def _plain(data: bytes) -> str:
    return decode(data)


def _csv(data: bytes) -> str:
    text = decode(data)
    sample = text[:8192]
    try:
        dialect: Any = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows: list[list[Any]] = []
    total = 0
    try:
        for row in csv.reader(io.StringIO(text), dialect):
            total += 1
            if len(rows) < MAX_ROWS:
                rows.append(row)
    except csv.Error:
        raise Corrupt("the file is not valid CSV") from None
    width = max((len(r) for r in rows), default=0)
    notes = []
    if total > MAX_ROWS:
        notes.append(f"only the first {MAX_ROWS} of {total} rows are shown")
    if width > MAX_COLS:
        notes.append(f"only the first {MAX_COLS} of {width} columns are shown")
        rows = [row[:MAX_COLS] for row in rows]
    # What was left out comes before the table, so that the cut of a long text never takes it away.
    clipped = f"_({'; '.join(notes)})_\n\n" if notes else ""
    return f"{clipped}{table(rows)}"


# ---- HTML ---------------------------------------------------------------------------------------------------


def html_to_markdown(html: str) -> str:
    """HTML as Markdown: headings, lists, tables (the first row as the header), code, emphasis and absolute links.
    Scripts, styles, forms and the like are dropped, a relative link keeps its text only, and an image its alt."""
    if len(html) > MAX_HTML:
        raise TooBig(f"the HTML is over {MAX_HTML} characters")
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(list(_DROPPED)):
        tag.decompose()
    for image in soup("img"):
        alt = image.get("alt")
        image.replace_with(f"[{alt}]" if isinstance(alt, str) and alt.strip() else "")
    for link in soup("a"):
        href = link.get("href")
        if not (isinstance(href, str) and _SAFE_LINK.match(href.strip())):
            link.unwrap()
        else:
            link.attrs = {"href": href.strip()}
    for grid in soup("table"):
        _header_row(grid)
        _flat_cells(grid)
    return markdownify.markdownify(str(soup), heading_style="ATX", bullets="-", escape_underscores=False)


def _header_row(grid: Tag) -> None:
    """A table's first row is its header in Markdown: a row of `td` becomes one of `th`, which the converter needs."""
    first = grid.find("tr")
    if isinstance(first, Tag) and not first.find("th"):
        for cell in first.find_all("td", recursive=False):
            cell.name = "th"


_BLOCKS = ("ul", "ol", "pre", "table", "div", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6")


def _flat_cells(grid: Tag) -> None:
    """A Markdown table row is one line: a cell holds inline text only, a bar in it is escaped, and a cell that holds
    blocks (a list, a code block, a nested table) keeps its text on one line."""
    for cell in grid.find_all(["td", "th"]):
        if not isinstance(cell, Tag):
            continue
        if cell.find(list(_BLOCKS)):
            cell.string = " ".join(cell.get_text(" ").split())
        for paragraph in cell.find_all("p"):
            paragraph.insert_after(" ")
            paragraph.unwrap()
        for line_break in cell.find_all("br"):
            line_break.replace_with(" ")
        for text in cell.find_all(string=True):
            if "|" in text:
                text.replace_with(text.replace("|", "\\|"))


def _html(data: bytes) -> str:
    return html_to_markdown(decode(data))


# ---- Word ---------------------------------------------------------------------------------------------------


def check_zip(data: bytes, *required: str) -> zipfile.ZipFile:
    """The archive of an Office file, after its entries and their declared sizes were checked."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise Corrupt("the file is not a valid Office document (it is not a zip archive)") from None
    entries = archive.infolist()
    if len(entries) > MAX_ZIP_ENTRIES:
        raise TooBig("the archive holds too many parts")
    if sum(e.file_size for e in entries) > MAX_UNPACKED or any(e.file_size > MAX_XML_PART for e in entries):
        raise TooBig("the archive unpacks to more than this server reads")
    names = {e.filename for e in entries}
    for name in required:
        if name not in names:
            raise Corrupt(f"the archive has no {name}: it is not the kind of document its name says")
    return archive


def _docx(data: bytes) -> str:
    check_zip(data, "word/document.xml")
    # Pictures are not read: no image is converted, so none is unpacked and none is embedded in the text.
    result = mammoth.convert_to_html(io.BytesIO(data), convert_image=lambda _image: [])
    text = html_to_markdown(result.value)
    return text or "_(the document has no text)_"


# ---- PowerPoint ---------------------------------------------------------------------------------------------


def _parse(archive: zipfile.ZipFile, name: str) -> Any:
    try:
        return SafeXml.fromstring(archive.read(name))
    except KeyError:
        raise Corrupt(f"the archive has no {name}") from None
    except SafeXml.ParseError:
        raise Corrupt(f"{name} is not valid XML") from None


def _relationships(archive: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """`{id: (type, target path inside the archive)}` of a part's relationships; none when it has no file."""
    folder, base = posixpath.split(part)
    rels = posixpath.join(folder, "_rels", base + ".rels")
    if rels not in archive.namelist():
        return {}
    found: dict[str, tuple[str, str]] = {}
    for rel in _parse(archive, rels).iter(f"{_REL}Relationship"):
        target = rel.get("Target") or ""
        if rel.get("TargetMode") == "External" or not rel.get("Id"):
            continue
        path = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target))
        found[str(rel.get("Id"))] = (str(rel.get("Type") or ""), path)
    return found


def _paragraph(p: Any) -> str:
    out: list[str] = []
    for node in p.iter():
        if node.tag == f"{_A}t" and node.text:
            out.append(node.text)
        elif node.tag in (f"{_A}br", f"{_A}tab"):
            out.append(" ")
    return " ".join("".join(out).split())


def _placeholder(shape: Any) -> str | None:
    ph = shape.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph")
    return None if ph is None else str(ph.get("type") or "body")


def _slide(archive: zipfile.ZipFile, part: str) -> tuple[str, list[str]]:
    """`(title, blocks)` of a slide, its text in the order of its shapes."""
    root = _parse(archive, part)
    title, blocks = "", []
    for node in root.iter():
        if node.tag == f"{_P}sp":
            kind = _placeholder(node)
            if kind in ("sldNum", "dt", "ftr", "hdr"):
                continue
            lines = [t for t in (_paragraph(p) for p in node.iter(f"{_A}p")) if t]
            if kind in ("title", "ctrTitle") and lines and not title:
                title = " ".join(lines)
            elif lines:
                bullets = kind in ("body", "obj")
                blocks.append("\n".join(f"- {t}" if bullets else t for t in lines))
        elif node.tag == f"{_A}tbl":
            rows = [
                [" ".join(_paragraph(p) for p in cell.iter(f"{_A}p")).strip() for cell in row.findall(f"{_A}tc")]
                for row in node.findall(f"{_A}tr")
            ]
            if rows:
                blocks.append(table(rows))
    return title, blocks


def _notes(archive: zipfile.ZipFile, slide: str) -> str:
    for kind, target in _relationships(archive, slide).values():
        if kind.endswith("/notesSlide") and target in archive.namelist():
            root = _parse(archive, target)
            lines = [
                t
                for sp in root.iter(f"{_P}sp")
                if _placeholder(sp) == "body"
                for t in (_paragraph(p) for p in sp.iter(f"{_A}p"))
                if t
            ]
            return " ".join(lines)
    return ""


def _slide_parts(archive: zipfile.ZipFile) -> list[str]:
    """The slides' parts in presentation order (their numeric order when the presentation does not say)."""
    names = archive.namelist()
    ordered: list[str] = []
    if "ppt/presentation.xml" in names:
        rels = _relationships(archive, "ppt/presentation.xml")
        for sld in _parse(archive, "ppt/presentation.xml").iter(f"{_P}sldId"):
            target = rels.get(str(sld.get(f"{_R}id")))
            if target and target[1] in names:
                ordered.append(target[1])
    if not ordered:
        found = [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        ordered = sorted(found, key=lambda n: int(re.sub(r"\D", "", n)))
    return ordered


def _pptx(data: bytes) -> str:
    archive = check_zip(data, "ppt/presentation.xml")
    slides = _slide_parts(archive)
    if not slides:
        return "_(the presentation has no slide)_"
    out: list[str] = []
    for number, part in enumerate(slides[:MAX_SLIDES], 1):
        title, blocks = _slide(archive, part)
        note = _notes(archive, part)
        body = [f"## Slide {number}" + (f": {title}" if title else ""), *blocks]
        if note:
            body.append(f"_Speaker notes:_ {note}")
        if len(body) == 1:
            body.append("_(no text)_")
        out.append("\n\n".join(body))
    if len(slides) > MAX_SLIDES:
        out.append(f"_({len(slides) - MAX_SLIDES} more slides not shown: at most {MAX_SLIDES} are read)_")
    return "\n\n".join(out)


# ---- PDF ----------------------------------------------------------------------------------------------------


def _pdf(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted:
        try:
            opened = reader.decrypt("")
        except Exception:
            raise Protected("the PDF is encrypted") from None
        if not opened:
            raise Protected("the PDF needs a password")
    pages = reader.pages
    total = len(pages)
    started = time.monotonic()
    out: list[str] = []
    size = failed = read = 0
    for number in range(min(total, MAX_PAGES)):
        if time.monotonic() - started > BUDGET_S:
            out.append(f"_(stopped after {read} of {total} pages: the conversion is limited to {BUDGET_S:.0f} s)_")
            break
        try:
            text = pages[number].extract_text() or ""
        except Exception:
            failed += 1
            text = ""
        read += 1
        text = _CONTROL.sub("", text).strip()
        if text:
            out.append(f"## Page {number + 1}\n\n{text}")
            size += len(text)
        if size > MAX_TEXT:
            break
    if not size:
        if failed and failed == read:
            raise Corrupt("no page of the PDF could be read")
        raise NoText("the PDF holds no text to extract")
    if total > MAX_PAGES:
        out.append(f"_({total - MAX_PAGES} more pages not shown: at most {MAX_PAGES} are read)_")
    if failed:
        out.append(f"_({failed} pages could not be read)_")
    return "\n\n".join(out)


_CONVERTERS: dict[str, Callable[[bytes], str]] = {
    "docx": _docx,
    "pptx": _pptx,
    "pdf": _pdf,
    "txt": _plain,
    "md": _plain,
    "csv": _csv,
    "html": _html,
}

__all__ = [
    "BUDGET_S",
    "EXTENSIONS",
    "Corrupt",
    "NoText",
    "Protected",
    "TooBig",
    "Unreadable",
    "cap",
    "extension_of",
    "html_to_markdown",
    "to_markdown",
]
