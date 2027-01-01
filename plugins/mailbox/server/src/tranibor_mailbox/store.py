# SPDX-License-Identifier: Apache-2.0
"""What the tools need of a mailbox: the IMAP client and the fake both give it."""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Selected:
    uid_validity: str
    #: The highest uid ever given in the folder, 0 for none.
    latest_uid: int


@dataclass(frozen=True, slots=True)
class Stored:
    uid: int
    received: datetime | None
    #: The headers alone, or the whole message.
    raw: bytes


class Session(Protocol):
    def select(self, folder: str, *, write: bool = False) -> Selected: ...
    def uids_after(self, uid: int, limit: int) -> list[int]:
        """The first `limit` uids above `uid` in the selected folder, ascending."""
        ...

    def headers(self, uids: list[int]) -> list[Stored]: ...
    def size(self, uid: int) -> int | None:
        """None: no such message."""
        ...

    def fetch(self, uid: int) -> Stored | None: ...
    def find(self, message_id: str) -> int | None:
        """The uid of a message of the selected folder with this `Message-ID`."""
        ...

    def append(self, folder: str, raw: bytes) -> None: ...
    def move(self, uid: int, folder: str) -> None: ...
    def sent_folder(self) -> str:
        """The folder the server marks as the sent one, else `Sent`."""
        ...


class Store(Protocol):
    def session(self) -> AbstractContextManager[Session]: ...


class Outbox(Protocol):
    def send(self, sender: str, recipients: list[str], raw: bytes) -> None:
        """Returns once the server took the message. `Refused` and `Unreachable`: it did not. `InDoubt`: the
        message left and no answer says what became of it."""
        ...
