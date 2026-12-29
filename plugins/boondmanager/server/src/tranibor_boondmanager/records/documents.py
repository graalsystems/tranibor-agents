# SPDX-License-Identifier: Apache-2.0
"""The files attached to a record: read as text, added, removed. One family (`documents`), closed by default.

A file is untrusted: it is whatever a person, or a candidate, sent. Nothing of it is run, it is parsed in a process of
its own with a ceiling on memory and time (`extract.py`), and what it says is data. A PDF gives its text layer, a Word
file its paragraphs, a text file itself; an image or a scan has no text here and says so.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import re
import sys
from typing import Any, Final

from ..errors import NotFound, Refused, Unanswered
from . import card, extract, wording
from .extract import DOCX, MAX_CHARACTERS
from .extract import TEXTS as _TEXTS
from .records import Record, Records, bare, bare_id
from .registry import RecordType
from .values import mask, refuse_bank_details

MAX_READ: Final = 10_000_000
MAX_SENT: Final = 1_000_000
#: Seconds a conversion may take. One runs at a time: with the server, it fits in the 512 MB the platform gives.
BUDGET: Final = 20.0
_READING: Final = asyncio.Semaphore(1)

_ID = re.compile(r"[1-9]\d{0,11}(_[a-z]{1,32})?")
_FILE_NAME = re.compile(r"[^\x00-\x1f/\\]{1,150}")
#: What may be attached: the media type of each extension, and how the bytes of a true one begin.
KINDS: Final[dict[str, tuple[str, bytes]]] = {
    "pdf": ("application/pdf", b"%PDF-"),
    "docx": (DOCX, b"PK\x03\x04"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", b"PK\x03\x04"),
    "pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", b"PK\x03\x04"),
    "png": ("image/png", b"\x89PNG"),
    "jpg": ("image/jpeg", b"\xff\xd8\xff"),
    "jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    "txt": ("text/plain", b""),
    "csv": ("text/csv", b""),
    "md": ("text/markdown", b""),
}


def _document_id(value: str) -> str:
    if not _ID.fullmatch(value):
        raise Refused('`document_id` is the id get_record gives, whole, such as "12" or "12_resume"')
    return value


async def text_of(data: bytes, media: str, name: str) -> str | None:
    """The text of a file, read by a process of its own that is killed at the end of its budget."""
    # what BoondManager calls the file goes on a command line: no null byte, no half of a character
    media, name = ("".join(c for c in word if c.isprintable())[-150:] for word in (media, name))
    async with _READING:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-m", extract.__name__, media, name,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env={},
        )  # fmt: skip
        try:
            told, _ = await asyncio.wait_for(process.communicate(data), BUDGET)
        except TimeoutError:
            told = b""
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    if process.returncode != 0 or not told:
        raise Refused("the file asks for more than this server gives to read one: open it in BoondManager")
    answer = json.loads(told)
    if "unreadable" in answer:
        raise Refused(str(answer["unreadable"]))
    return None if answer["text"] is None else str(answer["text"])


class Documents:
    def __init__(self, records: Records) -> None:
        self.records = records
        self.client = records.client

    async def read(self, document_id: str) -> dict[str, Any]:
        self.records.require("documents")
        found = _document_id(document_id)
        data, media, name = await self.client.download(
            f"/documents/{found}", missing_is=f"document {found}", most=MAX_READ
        )
        out: dict[str, Any] = {"id": found, "file_name": name, "media_type": media, "bytes": len(data)}
        text = await text_of(data, media, name)
        text = mask(text.replace("\x00", "")).strip() if text else ""
        if not text:
            return {**out, "note": "no text to read: a scan, an image or a format this server does not open"}
        out["text"] = text[:MAX_CHARACTERS]
        if len(text) > MAX_CHARACTERS:
            out["note"] = f"cut at {MAX_CHARACTERS} characters"
        return out

    # ─────────────────────────── attach ───────────────────────────

    def _parent(self, record_type: str) -> RecordType:
        self.records.require("documents")
        entry = self.records.opened(record_type)
        if entry.document_parent is None:
            raise Refused(f"no file is attached to a {entry.name}")
        return entry

    @staticmethod
    def _file(file_name: str, text: str | None, content_base64: str | None) -> tuple[str, bytes, str]:
        extension = file_name.rpartition(".")[2].lower()
        if not _FILE_NAME.fullmatch(file_name) or extension not in KINDS:
            raise Refused(f"`file_name` is a plain name ending in one of {', '.join(KINDS)}")
        if (text is None) == (content_base64 is None):
            raise Refused("give the file once: `text`, or `content_base64`")
        if text is not None:
            if extension not in _TEXTS:
                raise Refused(f"`text` makes a {', '.join(_TEXTS)} file; give the bytes of a {extension}")
            data = text.encode()
        else:
            assert content_base64 is not None
            try:
                data = base64.b64decode(content_base64, validate=True)
            except (binascii.Error, ValueError):
                raise Refused("`content_base64` is not base64") from None
            if extension in _TEXTS:
                refuse_bank_details(data.decode("utf-8", errors="replace"), "the file")
        media, begins = KINDS[extension]
        if not data or len(data) > MAX_SENT:
            raise Refused(f"a file is 1 byte to {MAX_SENT // 1_000_000} MB; attach a larger one in BoondManager")
        if not data.startswith(begins):
            raise Refused(f"the bytes are not those of a {extension}")
        return file_name, data, media

    async def preview_attach(
        self, record_type: str, record_id: str, file_name: str, text: str | None, content_base64: str | None
    ) -> dict[str, Any]:
        entry = self._parent(record_type)
        name, data, media = self._file(file_name, text, content_base64)
        record = await self.records.whose(entry, await self.records.read(entry, bare_id(record_id, "id")))
        out: dict[str, Any] = {"attaches": name, "to": record.title, "media_type": media, "bytes": len(data)}
        if text is not None:
            out["begins"] = card.plain(mask(text[:400]))
            if len(text) > 400:
                out["and"] = f"{len(text) - 400} more characters, not shown here"
        if same := [d["id"] for d in record.documents() if d["name"].casefold() == name.casefold()]:
            out["already_there_under_this_name"] = same
        begins = text and "\n".join(out[key] for key in ("begins", "and") if key in out)
        out["card"] = wording.attached(name, wording.one(entry, record.name), len(data), begins, bool(same))
        return out

    async def attach(
        self, record_type: str, record_id: str, file_name: str, text: str | None, content_base64: str | None
    ) -> dict[str, Any]:
        entry = self._parent(record_type)
        file = self._file(file_name, text, content_base64)
        assert entry.document_parent
        record = await self.records.read(entry, bare_id(record_id, "id"))  # read for what it refuses
        form = {"parentType": entry.document_parent, "parentId": record.id}
        try:
            body = await self.client.request("POST", "/documents", form=form, file=file)
        except Unanswered as error:
            raise Unanswered(f"{bare(error)}; the file may be there: read the record before trying again") from error
        data = body.get("data")
        found = data[0] if isinstance(data, list) and data else data
        return {
            "status": "attached",
            "file_name": file_name,
            "id": str(found.get("id", "")) if isinstance(found, dict) else "",
        }

    # ─────────────────────────── delete ───────────────────────────

    async def _held(
        self, record_type: str, record_id: str, document_id: str
    ) -> tuple[RecordType, Record, dict[str, str]]:
        """The record and the file, which must be one of its own."""
        entry = self._parent(record_type)
        if not self.records.allow_delete:
            raise Refused("the administrator of this connector has not allowed deletions (`allow_delete`)")
        record = await self.records.read(entry, bare_id(record_id, "id"))
        wanted = _document_id(document_id)
        for document in record.documents():
            if document["id"] == wanted:
                return entry, record, document
        raise NotFound(f"the {entry.name} {record.id} has no document {wanted}")

    async def preview_delete(self, record_type: str, record_id: str, document_id: str) -> dict[str, Any]:
        entry, record, document = await self._held(record_type, record_id, document_id)
        record = await self.records.whose(entry, record)
        name = document["name"] or f"document {document['id']}"
        told = wording.file_deleted(name, wording.one(entry, record.name))
        return {"deletes": name, "from": record.title, "card": told}

    async def delete(self, record_type: str, record_id: str, document_id: str) -> dict[str, Any]:
        _, _, document = await self._held(record_type, record_id, document_id)
        await self.client.request("DELETE", f"/documents/{document['id']}", missing_is=f"document {document['id']}")
        return {"status": "deleted", "id": document["id"], "file_name": document["name"]}
