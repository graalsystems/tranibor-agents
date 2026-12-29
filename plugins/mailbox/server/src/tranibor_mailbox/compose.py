# SPDX-License-Identifier: Apache-2.0
"""A message this server writes: plain text, at most one file, and the identifiers that keep a thread."""

from __future__ import annotations

from email import policy
from email.message import EmailMessage
from email.utils import formatdate

#: Long references keep their first (the thread) and their last ones (RFC 5322 3.6.4 allows a trim).
MAX_REFERENCES = 20
#: A line of 998 at most (RFC 5322), not of 78: folding a long `Message-ID` at 78 writes it as an encoded word,
#: which no search finds again.
_WIRE = policy.SMTP.clone(cte_type="7bit", max_line_length=998)


def build(
    *,
    sender: str,
    recipients: list[str],
    subject: str,
    text: str,
    message_id: str,
    reply_to: str = "",
    references: list[str] | None = None,
    attachment: tuple[str, str, bytes] | None = None,
) -> bytes:
    message = EmailMessage(policy=_WIRE)
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=False, usegmt=True)
    message["Message-ID"] = message_id
    if reply_to:
        chain = [r for r in (references or []) if r != reply_to]
        if len(chain) >= MAX_REFERENCES:
            chain = [chain[0], *chain[-(MAX_REFERENCES - 2) :]]
        message["In-Reply-To"] = reply_to
        message["References"] = " ".join([*chain, reply_to])
    message.set_content(text)
    if attachment is not None:
        name, media_type, data = attachment
        main, _, sub = media_type.partition("/")
        if main in ("multipart", "message") or not sub or not (main.isascii() and sub.isascii()):
            main, sub = "application", "octet-stream"
        message.add_attachment(data, maintype=main, subtype=sub.split(";")[0].strip(), filename=name)
    return message.as_bytes()
