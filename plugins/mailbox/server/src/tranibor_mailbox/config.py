# SPDX-License-Identifier: Apache-2.0
"""Configuration, read from the environment once at start-up.

The platform fills these variables from `servers/mailbox.yaml`. `MAILBOX_FAKE=1` replaces the mail servers with a
seeded in-memory mailbox, so tests and demos need no network.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from pydantic import SecretStr

from .envs import CommonSettings, common
from .net import MailServerAddress, parse_address

FAKE_ADDRESS = "office@mailbox.example"
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


def is_address(value: str) -> bool:
    return len(value) <= 254 and _ADDRESS.fullmatch(value) is not None


class Settings(CommonSettings):
    #: The mailbox's own address, which is also the name it signs in with.
    address: str
    imap: MailServerAddress | None = None
    smtp: MailServerAddress | None = None
    folder: str = "INBOX"
    #: Empty: the folder the server marks `\Sent`, else `Sent`.
    sent_folder: str = ""
    password: SecretStr = SecretStr("")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        import os

        source = os.environ if env is None else env
        base = common(source, "mailbox")
        folder = source.get("MAILBOX_FOLDER", "").strip() or "INBOX"
        sent = source.get("MAILBOX_SENT_FOLDER", "").strip()
        if source.get("MAILBOX_FAKE", "") in ("1", "true", "yes"):
            return cls.model_validate({**base, "address": FAKE_ADDRESS, "fake": True, "sent_folder": "Sent"})
        address = source.get("MAILBOX_ADDRESS", "").strip()
        if not is_address(address):
            raise ValueError("MAILBOX_ADDRESS is required: the mailbox's own address, in ASCII")
        password = source.get("MAILBOX_PASSWORD", "")
        if not password or not password.isascii() or not password.isprintable():
            raise ValueError("MAILBOX_PASSWORD is required, in printable ASCII: an application password")
        return cls.model_validate(
            {
                **base,
                "address": address,
                "imap": parse_address(source.get("MAILBOX_IMAP", "").strip(), ("imaps",), "MAILBOX_IMAP"),
                "smtp": parse_address(source.get("MAILBOX_SMTP", "").strip(), ("smtps", "smtp"), "MAILBOX_SMTP"),
                "folder": folder,
                "sent_folder": sent,
                "password": SecretStr(password),
            }
        )
