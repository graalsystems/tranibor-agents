# SPDX-License-Identifier: Apache-2.0
"""The files of a post, read and refused before anything leaves.

A file comes in the call as a `data:` URI: the platform puts it there when an approved action leaves (core ADR 0397).
It is judged by its first bytes as well as by its declared type, and nothing is written to this server's disk.
Instagram takes JPEG images and MP4 videos: one image, 2 to 20 images shown as a carousel, or one video, a reel.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from typing import Any

from .errors import refused

#: What `file` looks like, in the descriptor and in the tool's own schema.
FILE_PATTERN = "^data:(image/jpeg|video/mp4);base64,"
_FILE = re.compile(FILE_PATTERN)
MAX_FILES = 20
MAX_ALT = 1000
MAX_IMAGE_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Media:
    media_type: str
    content: bytes
    alt_text: str = ""

    @property
    def video(self) -> bool:
        return self.media_type == "video/mp4"

    @property
    def extension(self) -> str:
        return "mp4" if self.video else "jpg"


def _read(entry: dict[str, Any], position: int) -> Media:
    where = f"`media[{position}]`"
    file = str(entry.get("file") or "")
    if not _FILE.match(file):
        raise refused("invalid", f"{where}: Instagram takes a JPEG image or an MP4 video")
    head, _, encoded = file.partition(",")
    media_type = head.removeprefix("data:").removesuffix(";base64")
    try:
        content = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise refused("invalid", f"{where}: `file` is not valid base64") from None
    media = Media(media_type, content, str(entry.get("alt_text") or "").strip())
    if not (content[4:8] == b"ftyp" if media.video else content.startswith(b"\xff\xd8\xff")):
        raise refused("invalid", f"{where}: the file is not the {media_type} it says it is")
    if not media.video and len(content) > MAX_IMAGE_BYTES:
        raise refused("invalid", f"{where}: Instagram takes an image of at most 8 MB")
    if len(media.alt_text) > MAX_ALT:
        raise refused("too_long", f"{where}: `alt_text` is at most {MAX_ALT} characters")
    if media.alt_text and media.video:
        raise refused("invalid", f"{where}: Instagram takes an `alt_text` for an image only")
    return media


def read_media(entries: list[dict[str, Any]]) -> list[Media]:
    """The files of one post, each one Instagram could take."""
    if not entries:
        raise refused("invalid", "`media` needs at least one file")
    if len(entries) > MAX_FILES:
        raise refused("invalid", f"Instagram takes at most {MAX_FILES} images in a carousel")
    files = [_read(entry, position) for position, entry in enumerate(entries)]
    if len(files) > 1 and any(file.video for file in files):
        raise refused("invalid", "a post is images, or one video (a reel), never a mix")
    return files
