# SPDX-License-Identifier: Apache-2.0
"""Images, a document or a video under a post: what is accepted, and how it is handed to LinkedIn.

A file comes in the call as a `data:` URI: the platform puts it there when an approved action leaves (core ADR 0397).
It is judged by its first bytes as well as by its declared type, and nothing is written to disk.

LinkedIn takes the file first and the post after. Until the post exists nobody sees the file, so a failure before it
publishes nothing. Two ways, which do not mix (each names its files its own way):

- **versioned**: `/rest/images`, `/rest/documents`, `/rest/videos`, then `/rest/posts`;
- **share**: `/v2/assets`, then `/v2/ugcPosts`, documented for an application with "Share on LinkedIn" alone. It takes
  images and videos. LinkedIn documents no way to send a document there.

LinkedIn answers with the address each file goes to. The person's token goes with it (never with a video, as LinkedIn
asks), so an address that is not LinkedIn's own is refused.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from .errors import Failure, refused
from .linkedin import LinkedIn, urn_path

Kind = Literal["image", "document", "video"]

#: What `file` looks like, in the descriptor and in the tool's own schema.
FILE_PATTERN = "^data:(image/(png|jpeg|gif)|application/pdf|video/mp4);base64,"
_FILE = re.compile(FILE_PATTERN)
_KINDS: dict[str, Kind] = {
    "image/png": "image",
    "image/jpeg": "image",
    "image/gif": "image",
    "application/pdf": "document",
    "video/mp4": "video",
}
MAX_IMAGES = 20
MAX_ALT = 4086
MAX_TITLE = 200
#: How long LinkedIn is given to read a file before the post is given up, and how often it is asked.
READY_WITHIN_S = 90.0
ASK_EVERY_S = 2.0

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class Media:
    kind: Kind
    content: bytes
    alt_text: str = ""
    title: str = ""


def _is_what_it_says(media_type: str, content: bytes) -> bool:
    if media_type == "video/mp4":
        return content[4:8] == b"ftyp"
    starts = {
        "image/png": (b"\x89PNG\r\n\x1a\n",),
        "image/jpeg": (b"\xff\xd8\xff",),
        "image/gif": (b"GIF87a", b"GIF89a"),
        "application/pdf": (b"%PDF-",),
    }
    return content.startswith(starts[media_type])


def _read(entry: dict[str, Any], position: int) -> Media:
    where = f"`media[{position}]`"
    file = str(entry.get("file") or "")
    if not _FILE.match(file):
        raise refused("invalid", f"{where}: `file` is a PNG, JPEG or GIF image, a PDF or an MP4 video")
    head, _, encoded = file.partition(",")
    media_type = head.removeprefix("data:").removesuffix(";base64")
    try:
        content = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise refused("invalid", f"{where}: `file` is not valid base64") from None
    if not _is_what_it_says(media_type, content):
        raise refused("invalid", f"{where}: the file is not the {media_type} it says it is")
    kind = _KINDS[media_type]
    alt_text, title = str(entry.get("alt_text") or "").strip(), str(entry.get("title") or "").strip()
    if len(alt_text) > MAX_ALT:
        raise refused("too_long", f"{where}: `alt_text` is at most {MAX_ALT} characters")
    if len(title) > MAX_TITLE:
        raise refused("too_long", f"{where}: `title` is at most {MAX_TITLE} characters")
    if alt_text and kind != "image":
        raise refused("invalid", f"{where}: LinkedIn takes an `alt_text` for an image only")
    if kind == "document" and not title:
        raise refused("title_required", f"{where}: LinkedIn shows a document under its title: give `title`")
    return Media(kind, content, alt_text, title)


def read_media(entries: list[dict[str, Any]]) -> list[Media]:
    """The files of one post: 1 to 20 images, or one document, or one video. Raises before anything is sent."""
    if not entries:
        raise refused("invalid", "`media` needs at least one file")
    if len(entries) > MAX_IMAGES:
        raise refused("invalid", f"LinkedIn takes at most {MAX_IMAGES} images in a post")
    files = [_read(entry, position) for position, entry in enumerate(entries)]
    if len(files) > 1 and any(file.kind != "image" for file in files):
        raise refused("invalid", "a LinkedIn post carries images, or one document, or one video, never a mix")
    return files


def _named(answer: dict[str, Any], *path: str) -> Any:
    value: Any = answer.get("value")
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _urn(answer: dict[str, Any], key: str, prefix: str) -> str:
    urn = _named(answer, key)
    if not isinstance(urn, str) or not urn.startswith(prefix):
        raise Failure("backend_error", "LinkedIn did not say where the file goes: nothing was published")
    return urn


class Uploads:
    """Hands files to LinkedIn, and answers the `content` of the post that shows them."""

    def __init__(self, linkedin: LinkedIn, sleep: Sleep = asyncio.sleep) -> None:
        self.linkedin = linkedin
        self.sleep = sleep

    # ─── versioned: /rest ───

    async def versioned(self, token: str, author: str, files: list[Media]) -> dict[str, Any]:
        """The `content` of a `/rest/posts` body."""
        urns = [await self._send(token, author, file) for file in files]
        for file, urn in zip(files, urns, strict=True):
            await self._until_ready(token, file, urn)
        if len(files) > 1:
            images = [_with(id=urn, altText=file.alt_text) for file, urn in zip(files, urns, strict=True)]
            return {"multiImage": {"images": images}}
        return {"media": _with(id=urns[0], altText=files[0].alt_text, title=files[0].title)}

    async def _send(self, token: str, author: str, file: Media) -> str:
        path = f"/rest/{file.kind}s"
        asked: dict[str, Any] = {"owner": author}
        if file.kind == "video":
            asked |= {"fileSizeBytes": len(file.content), "uploadCaptions": False, "uploadThumbnail": False}
        answer = await self.linkedin.json(
            token, "POST", path, query={"action": "initializeUpload"}, body={"initializeUploadRequest": asked}
        )
        urn = _urn(answer, file.kind, f"urn:li:{file.kind}:")
        if file.kind != "video":
            await self.linkedin.upload(_named(answer, "uploadUrl"), file.content, token)
            return urn
        parts = _named(answer, "uploadInstructions")
        etags: list[str] = []
        sent = 0
        for part in parts if isinstance(parts, list) else []:
            first, last = part.get("firstByte"), part.get("lastByte")
            if first != sent or not isinstance(last, int) or last < sent:
                raise Failure("backend_error", "LinkedIn cut the video in parts that do not follow: nothing published")
            etags.append(await self.linkedin.upload(part.get("uploadUrl"), file.content[first : last + 1], None))
            sent = last + 1
        if sent != len(file.content):
            raise Failure("backend_error", "LinkedIn did not ask for the whole video: nothing was published")
        finished = {"video": urn, "uploadToken": _named(answer, "uploadToken") or "", "uploadedPartIds": etags}
        await self.linkedin.request(
            token, "POST", path, query={"action": "finalizeUpload"}, body={"finalizeUploadRequest": finished}
        )
        return urn

    async def _until_ready(self, token: str, file: Media, urn: str) -> None:
        """Waits until LinkedIn has read the file: a post naming one it has not read may show nothing."""
        waited = 0.0
        while True:
            try:
                state = (await self.linkedin.json(token, "GET", f"/rest/{file.kind}s/{urn_path(urn)}")).get("status")
            except Failure as failure:
                if str(failure).startswith("refused: forbidden"):
                    return  # an application that may write and not read: LinkedIn judges the post itself
                raise
            if state == "AVAILABLE":
                return
            if state == "PROCESSING_FAILED":
                raise refused("media_rejected", f"LinkedIn could not read the {file.kind}: nothing was published")
            if waited >= READY_WITHIN_S:
                raise Failure("backend_error", f"LinkedIn is still reading the {file.kind}: nothing was published")
            await self.sleep(ASK_EVERY_S)
            waited += ASK_EVERY_S

    # ─── share: /v2 ───

    async def share(self, token: str, author: str, files: list[Media]) -> dict[str, Any]:
        """The `shareMediaCategory` and `media` of a `/v2/ugcPosts` body."""
        kind = files[0].kind
        if kind == "document":
            raise Failure(
                "not_supported",
                "LinkedIn refuses a document to this application, and documents no other way to send one: send the "
                "pages as images, or use an application with the Community Management API. Nothing was published",
            )
        media = []
        for file in files:
            answer = await self.linkedin.json(
                token,
                "POST",
                "/v2/assets",
                query={"action": "registerUpload"},
                body={
                    "registerUploadRequest": {
                        "recipes": [f"urn:li:digitalmediaRecipe:feedshare-{kind}"],
                        "owner": author,
                        "serviceRelationships": [
                            {"relationshipType": "OWNER", "identifier": "urn:li:userGeneratedContent"}
                        ],
                    }
                },
            )
            asset = _urn(answer, "asset", "urn:li:digitalmediaAsset:")
            address = _named(
                answer,
                "uploadMechanism",
                "com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest",
                "uploadUrl",
            )
            await self.linkedin.upload(address, file.content, token if kind == "image" else None)
            entry: dict[str, Any] = {"status": "READY", "media": asset}
            if file.alt_text:
                entry["description"] = {"text": file.alt_text}
            if file.title:
                entry["title"] = {"text": file.title}
            media.append(entry)
        return {"shareMediaCategory": kind.upper(), "media": media}


def _with(**fields: str) -> dict[str, str]:
    return {name: value for name, value in fields.items() if value}
