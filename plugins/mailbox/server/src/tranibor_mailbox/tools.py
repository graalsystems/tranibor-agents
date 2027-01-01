# SPDX-License-Identifier: Apache-2.0
"""The five tools. Reads open the mailbox read-only and mark nothing as read; `send_message` sends once."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import re
from collections import OrderedDict
from collections.abc import Callable, Coroutine
from typing import Any

from . import compose, mime
from .config import Settings, is_address
from .errors import InDoubt, Refused, Unreachable
from .store import Outbox, Session, Store

PAGE = 50
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
#: The largest message read whole: an attachment of 10 MiB weighs 14 once encoded, and a mail may carry two.
MAX_MESSAGE_BYTES = 36 * 1024 * 1024
MAX_RECIPIENTS = 10
MAX_SUBJECT = 500
MAX_BODY = 200_000
_ACTION_KEY = re.compile(r"[A-Za-z0-9_.:-]{8,128}")
_RECIPIENT = re.compile(r"\s*(?:[^<>@]*<([^<>\s]+)>|([^<>\s]+))\s*")
#: Outcomes remembered while the process lives: what a retry is answered without asking the mailbox.
REMEMBERED = 1000


def recipients_of(to: str) -> list[str]:
    found: list[str] = []
    for item in re.split(r"[,;]", to):
        if not item.strip():
            continue
        match = _RECIPIENT.fullmatch(item)
        address = (match.group(1) or match.group(2)) if match else ""
        if not is_address(address):
            raise Refused("`to` takes e-mail addresses in ASCII, separated by commas")
        if address not in found:
            found.append(address)
    if not found or len(found) > MAX_RECIPIENTS:
        raise Refused(f"`to` takes 1 to {MAX_RECIPIENTS} addresses")
    return found


def _file(attachment: dict[str, Any] | None) -> tuple[str, str, bytes] | None:
    if not attachment:
        return None
    name, media_type, content = (attachment.get(k) for k in ("name", "media_type", "content_base64"))
    if not (isinstance(name, str) and isinstance(media_type, str) and isinstance(content, str)):
        raise Refused("`attachment` is a file the platform hands over: { name, media_type, content_base64 }")
    if len(content) > (MAX_ATTACHMENT_BYTES + 2) // 3 * 4:
        raise Refused("the attachment weighs more than 10 MiB")
    try:
        data = base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError):
        raise Refused("the attachment's content is not base64") from None
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise Refused("the attachment weighs more than 10 MiB")
    name = mime.one_line(name).replace("\\", "/").rsplit("/", 1)[-1][-255:]
    return name or "file", media_type.strip().lower(), data


class MailTools:
    def __init__(self, settings: Settings, store: Store, outbox: Outbox) -> None:
        self.settings = settings
        self.store = store
        self.outbox = outbox
        #: One send or move at a time: a retry waits for the attempt it retries, then reads its outcome.
        self._writing = asyncio.Lock()
        #: action_key (or a move) to its answer; None while nobody knows.
        self._journal: OrderedDict[str, dict[str, Any] | None] = OrderedDict()
        self._tasks: set[asyncio.Task[Any]] = set()

    def _remember(self, key: str, answer: dict[str, Any] | None) -> None:
        self._journal[key] = answer
        self._journal.move_to_end(key)
        while len(self._journal) > REMEMBERED:
            self._journal.popitem(last=False)

    async def _to_the_end(self, work: Coroutine[Any, Any, dict[str, Any]]) -> dict[str, Any]:
        """A write goes to its end even when the caller hangs up: its outcome is what a retry reads."""
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return await asyncio.shield(task)

    async def _read[T](self, read: Callable[[Session], T]) -> T:
        def run() -> T:
            with self.store.session() as session:
                return read(session)

        return await asyncio.to_thread(run)

    # ───────────────────────────── Reads ─────────────────────────────

    async def list_messages(self, after_uid: int = 0, limit: int = PAGE, latest: bool = False) -> dict[str, Any]:
        def read(session: Session) -> dict[str, Any]:
            selected = session.select(self.settings.folder)
            found: list[dict[str, Any]] = []
            if not latest:
                uids = session.uids_after(max(after_uid, 0), max(1, min(limit, PAGE)))
                found = [
                    mime.summary(s.uid, selected.uid_validity, s.raw, s.received, self.settings.address)
                    for s in sorted(session.headers(uids), key=lambda s: s.uid)
                ]
            return {"uid_validity": selected.uid_validity, "latest_uid": selected.latest_uid, "messages": found}

        return await self._read(read)

    async def read_message(self, uid: int) -> dict[str, Any]:
        def read(session: Session) -> dict[str, Any]:
            selected = session.select(self.settings.folder)
            answer: dict[str, Any] = {
                "uid_validity": selected.uid_validity,
                "latest_uid": selected.latest_uid,
                "messages": [],
            }
            size = session.size(uid) if uid > 0 else None
            if size is None:
                return answer
            if size > MAX_MESSAGE_BYTES:
                for head in session.headers([uid]):
                    said = mime.summary(uid, selected.uid_validity, head.raw, head.received, self.settings.address)
                    said["text"] = "(This message is too large to be read here. Open it in the mailbox.)"
                    answer["messages"] = [said]
                return answer
            stored = session.fetch(uid)
            if stored is not None:
                answer["messages"] = [
                    mime.whole(uid, selected.uid_validity, stored.raw, stored.received, self.settings.address)
                ]
            return answer

        return await self._read(read)

    async def read_attachment(self, uid: int, part: str) -> dict[str, Any]:
        def read(session: Session) -> dict[str, Any]:
            session.select(self.settings.folder)
            size = session.size(uid) if uid > 0 else None
            if size is None:
                raise Refused(f"there is no message {uid}")
            if size > MAX_MESSAGE_BYTES:
                raise Refused("the message is too large to be read here")
            stored = session.fetch(uid)
            if stored is None:
                raise Refused(f"there is no message {uid}")
            _, files = mime.parts_of(mime.parse(stored.raw))
            found = next((f for f in files if f.part == part), None)
            if found is None:
                raise Refused(f"message {uid} has no attachment at part {part[:64]!r}")
            if len(found.data) > MAX_ATTACHMENT_BYTES:
                raise Refused("the attachment weighs more than 10 MiB")
            return {
                "name": found.name,
                "media_type": found.media_type,
                "content_base64": base64.b64encode(found.data).decode("ascii"),
            }

        return await self._read(read)

    # ───────────────────────────── Writes ─────────────────────────────

    def message_id(self, action_key: str) -> str:
        """The same for every attempt of one action: what a retry looks for."""
        domain = self.settings.address.rsplit("@", 1)[-1]
        return f"<{hashlib.sha256(action_key.encode()).hexdigest()[:40]}.mb@{domain}>"

    async def send_message(
        self,
        to: str,
        subject: str,
        text: str,
        reply_to_message: str = "",
        attachment: dict[str, Any] | None = None,
        action_key: str = "",
    ) -> dict[str, Any]:
        if not _ACTION_KEY.fullmatch(action_key):
            raise Refused("`action_key` is filled by the platform: a message is sent by a governed action")
        recipients = recipients_of(to)
        subject = mime.one_line(subject)
        if len(subject) > MAX_SUBJECT:
            raise Refused(f"`subject` takes at most {MAX_SUBJECT} characters")
        if len(text) > MAX_BODY:
            raise Refused(f"`text` takes at most {MAX_BODY} characters")
        file = _file(attachment)
        if not text.strip() and file is None:
            raise Refused("the message is empty")
        reply_to = reply_to_message.strip()
        if reply_to and mime.identifiers(reply_to) != [reply_to]:
            raise Refused("`reply_to_message` is the `message_id` of the message answered, `<...>`")

        async def send() -> dict[str, Any]:
            async with self._writing:
                return await asyncio.to_thread(self._send, action_key, recipients, subject, text, reply_to, file)

        return await self._to_the_end(send())

    def _sent_folder(self, session: Session) -> str:
        return self.settings.sent_folder or session.sent_folder()

    def _send(
        self,
        key: str,
        recipients: list[str],
        subject: str,
        text: str,
        reply_to: str,
        file: tuple[str, str, bytes] | None,
    ) -> dict[str, Any]:
        message_id = self.message_id(key)
        answer: dict[str, Any] = {
            "sent": True,
            "message_id": message_id,
            "recipients": len(recipients),
            "attachment_bytes": len(file[2]) if file else 0,
            "copy_in_sent": True,
        }
        if (known := self._journal.get(key)) is not None:
            return known
        unsure = key in self._journal
        references: list[str] = []
        try:
            with self.store.session() as session:
                sent_folder = self._sent_folder(session)
                session.select(sent_folder)
                if session.find(message_id) is not None:
                    self._remember(key, answer)
                    return answer
                if unsure:
                    raise InDoubt("an earlier attempt handed this message to the mail server, and nothing proves it")
                if reply_to:
                    references = self._references(session, reply_to, sent_folder)
        except (Refused, Unreachable) as error:
            if unsure:
                raise InDoubt("an earlier attempt may have sent this message, and the mailbox cannot say") from error
            raise
        raw = compose.build(
            sender=self.settings.address,
            recipients=recipients,
            subject=subject,
            text=text,
            message_id=message_id,
            reply_to=reply_to,
            references=references,
            attachment=file,
        )
        # Marked before it leaves: whatever interrupts from here, a second call does not send again.
        self._remember(key, None)
        try:
            self.outbox.send(self.settings.address, recipients, raw)
        except (Refused, Unreachable):
            del self._journal[key]
            raise
        except InDoubt:
            # Some providers file what they sent themselves: then there is no doubt.
            if not self._filed(message_id):
                raise
        self._remember(key, answer)
        answer["copy_in_sent"] = self._file_a_copy(message_id, raw)
        return answer

    def _references(self, session: Session, reply_to: str, sent_folder: str) -> list[str]:
        for folder in (self.settings.folder, sent_folder):
            session.select(folder)
            uid = session.find(reply_to)
            if uid is None:
                continue
            for head in session.headers([uid]):
                message = mime.parse(head.raw)
                return mime.identifiers(message.get("References")) or mime.identifiers(message.get("In-Reply-To"))
        return []

    def _filed(self, message_id: str) -> bool:
        try:
            with self.store.session() as session:
                session.select(self._sent_folder(session))
                return session.find(message_id) is not None
        except (Refused, Unreachable):
            return False

    def _file_a_copy(self, message_id: str, raw: bytes) -> bool:
        """The message was sent: nothing here may turn that into a failure."""
        try:
            with self.store.session() as session:
                folder = self._sent_folder(session)
                session.select(folder)
                if session.find(message_id) is None:
                    session.append(folder, raw)
            return True
        except (Refused, Unreachable, InDoubt):
            return False

    async def move_message(self, uid: int, folder: str, uid_validity: str = "") -> dict[str, Any]:
        if not folder.strip() or len(folder) > 200 or any(ord(c) < 32 for c in folder):
            raise Refused("`folder` is the name of a folder of the mailbox")

        def move() -> dict[str, Any]:
            with self.store.session() as session:
                selected = session.select(self.settings.folder, write=True)
                if uid_validity and uid_validity != selected.uid_validity:
                    raise Refused("the mailbox numbered its messages again: list them and choose again")
                key = f"move:{selected.uid_validity}:{uid}:{folder}"
                answer = {"moved": True, "uid": uid, "folder": folder}
                if key in self._journal:
                    if (known := self._journal[key]) is not None:
                        return known
                    raise InDoubt("an earlier attempt to move this message was cut off")
                if uid <= 0 or session.size(uid) is None:
                    raise Refused(f"there is no message {uid} in {self.settings.folder}")
                try:
                    session.move(uid, folder)
                except InDoubt:
                    self._remember(key, None)
                    raise
                self._remember(key, answer)
                return answer

        async def run() -> dict[str, Any]:
            async with self._writing:
                return await asyncio.to_thread(move)

        return await self._to_the_end(run())
