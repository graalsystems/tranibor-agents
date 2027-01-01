# SPDX-License-Identifier: Apache-2.0
"""A stranger's message, read as text: lying encodings, HTML, quoted history, automatic answers, the bounds."""

from __future__ import annotations

from typing import Any

import pytest

from tranibor_mailbox import mime

OWN = "office@mailbox.example"


def read(headers: str, body: bytes = b"hello") -> dict[str, Any]:
    raw = headers.encode("latin-1") + b"\r\n\r\n" + body
    return mime.whole(7, "1", raw, None, OWN)


@pytest.mark.parametrize(
    ("charset", "body"),
    [
        ("utf-8", "é \u2013 ok".encode("cp1252")),
        ("us-ascii", "é \u2013 ok".encode()),
        ("iso-8859-1", "é \u2013 ok".encode()),
        ("no-such-charset", "é \u2013 ok".encode("cp1252")),
    ],
)
def test_encodings_that_lie(charset: str, body: bytes) -> None:
    said = read(f"From: a@b.example\r\nContent-Type: text/plain; charset={charset}", body)
    assert said["text"] == "é \u2013 ok"


@pytest.mark.parametrize(
    "headers",
    [
        "From: =?bogus?x?zzz?= <a@b.example>\r\nSubject: =?utf-8?b?!!!?=",
        "From: \xff\xfe <<<\r\nSubject: \x81\x8d",
        "Content-Type: multipart/mixed; boundary=",
        "Content-Transfer-Encoding: base64\r\nDate: yesterday\r\nMessage-ID: \xe9",
        "",
    ],
)
def test_a_hostile_header_never_loses_the_message(headers: str) -> None:
    said = read(headers, b"????")
    assert said["uid"] == 7 and said["message_id"] and said["thread_id"]
    assert len(said["message_id"]) <= 998 and "text" in said


def test_html_becomes_text_without_the_unseen() -> None:
    text = mime.html_to_text(
        "<head><title>t</title></head><p>One<br>two &amp; three</p><script>bad()</script>"
        '<div hidden>unseen <span>too</span></div><div style="visibility: hidden">no</div><ul><li>four</ul>'
        '<img src="https://tracker.example/p"><a href="https://unknown.example/x">five</a>'
    )
    assert text.split() == ["One", "two", "&", "three", "four", "five"]


@pytest.mark.parametrize(
    "intro",
    [
        "On Mon, 2 Mar 2026, Office <o@x.example> wrote:",
        "On Mon, 2 Mar 2026 at 09:00 Office with a very long name\n<o@x.example> wrote:",
        "Le lun. 2 mars 2026, Atelier a écrit :",
        "-----Original Message-----",
        "________________________________\nFrom: Office\nSent: Monday",
    ],
)
def test_quoted_history_is_cut_and_marked(intro: str) -> None:
    assert mime.cut_quoted(f"Yes, Friday.\n\n{intro}\n> before\nbefore") == f"Yes, Friday.\n\n{mime.QUOTE_MARK}"


@pytest.mark.parametrize(
    "text",
    [
        "> what day?\nFriday.\n> what time?\nTen.",
        "-----Original Message-----\nFrom: x\nall there is",
        "---------- Forwarded message ----------\nFrom: x\nPlease handle this.",
        "> all quoted",
    ],
)
def test_what_is_not_history_stays(text: str) -> None:
    assert mime.cut_quoted(text) == text


@pytest.mark.parametrize(
    ("header", "automatic"),
    [
        ("Auto-Submitted: auto-generated", True),
        ("Auto-Submitted: no", False),
        ("X-Auto-Response-Suppress: All", True),
        ("Precedence: bulk", True),
        ("Precedence: list", True),
        ("Precedence: junk", True),
        ("List-Id: <a.b.example>", True),
        ("Return-Path: <>", True),
        ("Return-Path: <a@b.example>", False),
        ("Content-Type: multipart/report", True),
        ("Subject: hello", False),
    ],
)
def test_automatic_answers_are_marked(header: str, automatic: bool) -> None:
    assert read(f"From: a@b.example\r\n{header}")["automatic"] is automatic


def test_the_mailbox_s_own_address_is_automatic() -> None:
    assert read(f"From: {OWN.upper()}")["automatic"] is True


def test_200_kib_at_most() -> None:
    said = read("From: a@b.example\r\nContent-Type: text/plain; charset=utf-8", ("é" * 300_000).encode())
    assert len(said["text"].encode()) <= 200 * 1024 and said["text"].endswith(mime.CUT_MARK)


def test_the_sender_check_is_reported_as_unverified() -> None:
    said = read(
        "Authentication-Results: mx.provider.example; spf=pass smtp.mailfrom=b.example; dkim=fail; dmarc=fail\r\n"
        "Authentication-Results: forged.example; dmarc=pass\r\nFrom: a@b.example"
    )
    assert said["text"].endswith("not verified here: spf=pass, dkim=fail, dmarc=fail]")
    assert read("From: a@b.example")["text"] == "hello"
