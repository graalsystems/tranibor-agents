# SPDX-License-Identifier: Apache-2.0
"""The text of one file, in a process of its own: `python -m …extract`, the bytes on its input, JSON on its output.

A file is whatever a stranger sent, and a small one can ask for hours or gigabytes. The process has a ceiling on its
memory and its processor time and is killed at the end of its budget; it holds no secret, not even in its environment.
"""

from __future__ import annotations

import io
import json
import logging
import resource
import sys
import zipfile
from typing import Any, Final

from defusedxml.ElementTree import DefusedXMLParser
from pypdf import PdfReader

#: Characters of text read, one more than an answer shows so that a cut is known.
MAX_CHARACTERS: Final = 40_000
MAX_PAGES: Final = 100
MAX_UNPACKED: Final = 32_000_000
#: Elements of a Word document: a few hundred pages have fewer.
MAX_ELEMENTS: Final = 1_000_000
#: What the process may use.
MAX_MEMORY: Final = 300 * 1024 * 1024
MAX_SECONDS: Final = 15
DOCX: Final = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TEXTS: Final = ("txt", "csv", "md")
_W: Final = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class Unreadable(Exception):
    """What the caller is told."""


class _Enough(Exception):
    """The text is long enough, or the document is."""


class _Paragraphs:
    """The text of a Word document as it is parsed: nothing of its tree is kept."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.length = 0
        self.elements = 0
        self.in_text = 0

    def _add(self, text: str) -> None:
        self.parts.append(text)
        self.length += len(text)
        if self.length > MAX_CHARACTERS:
            raise _Enough

    def start(self, tag: str, attributes: dict[str, str]) -> None:
        self.elements += 1
        if self.elements > MAX_ELEMENTS:
            raise _Enough
        if tag == f"{_W}t":
            self.in_text += 1
        elif tag in (f"{_W}tab", f"{_W}br"):
            self._add(" ")

    def end(self, tag: str) -> None:
        if tag == f"{_W}t":
            self.in_text -= 1
        elif tag == f"{_W}p":
            self._add("\n")

    def data(self, text: str) -> None:
        if self.in_text:
            self._add(text)

    def close(self) -> None:
        return None


def _pdf(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise Unreadable("the PDF has a password: open it in BoondManager")
    out: list[str] = []
    length = 0
    for page in reader.pages[:MAX_PAGES]:
        out.append(page.extract_text() or "")
        length += len(out[-1])
        if length > MAX_CHARACTERS:
            break
    return "\n\n".join(out)


def _docx(data: bytes) -> str:
    found = _Paragraphs()
    parser = DefusedXMLParser(target=found, forbid_dtd=True)
    read = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive, archive.open("word/document.xml") as part:
        try:
            while chunk := part.read(65_536):
                read += len(chunk)
                if read > MAX_UNPACKED:
                    raise _Enough
                parser.feed(chunk)
            parser.close()
        except _Enough:
            pass
    return "".join(found.parts)


def text_of(data: bytes, media: str, name: str) -> str | None:
    """The text of a file; `None` when it has none that this server reads."""
    extension = name.rpartition(".")[2].lower()
    try:
        if data.startswith(b"%PDF-"):
            return _pdf(data)
        if data.startswith(b"PK\x03\x04"):
            return _docx(data) if extension == "docx" or media == DOCX else None
        if media.startswith("text/") or extension in TEXTS:
            return data[: 4 * MAX_CHARACTERS + 4].decode("utf-8", errors="replace")
    except Unreadable:
        raise
    except Exception:  # a parser fails in many ways on a damaged file, and none of them is worth a traceback
        raise Unreadable("the file is damaged or not what its name says: open it in BoondManager") from None
    return None


def main() -> None:
    # pypdf warns about what it finds in a file, and sometimes quotes it.
    logging.disable(logging.CRITICAL)
    resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    resource.setrlimit(resource.RLIMIT_CPU, (MAX_SECONDS, MAX_SECONDS))
    media, name = sys.argv[1:3]
    answer: dict[str, Any]
    try:
        text = text_of(sys.stdin.buffer.read(), media, name)
        # a PDF may give half of a character, which no answer carries
        whole = None if text is None else text[: MAX_CHARACTERS + 1].encode("utf-8", "replace").decode()
        answer = {"text": whole}
    except Unreadable as error:
        answer = {"unreadable": str(error)}
    sys.stdout.write(json.dumps(answer))


if __name__ == "__main__":
    main()
