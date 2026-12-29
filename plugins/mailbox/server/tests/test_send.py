# SPDX-License-Identifier: Apache-2.0
"""A message leaves once: what a retry, a lost answer and a lost connection do."""

from __future__ import annotations

import asyncio
import base64
import email
from email import policy

import pytest

from tranibor_mailbox import compose
from tranibor_mailbox.fake import PDF

from .conftest import KEY, Net, mcp_of, send


def sent_messages(net: Net) -> list[email.message.EmailMessage]:
    return [email.message_from_bytes(raw, policy=policy.default) for _, raw in net.smtps.accepted]


async def test_a_message_is_sent_and_filed(net: Net) -> None:
    runtime = net.runtime()
    answer = await mcp_of(runtime).call("send_message", **send(text="Ready.\n.a line that starts with a dot\n"))
    assert answer["sent"] and answer["copy_in_sent"]
    [message] = sent_messages(net)
    assert net.smtps.accepted[0][0] == ["nora.vale@client.example"]
    assert message["Message-ID"] == answer["message_id"] == runtime.tools.message_id(KEY)
    assert message.get_content().splitlines() == ["Ready.", ".a line that starts with a dot"]
    assert len(net.box.folders["Sent"].messages) == 1


def test_the_identifier_is_written_as_it_is_searched_for() -> None:
    """A long domain must not turn it into an encoded word: the retry would not find the message again."""
    long = f"<{'a' * 40}.mb@a-rather-long-domain-name-for-a-small-business.example>"
    raw = compose.build(
        sender="a@b.example", recipients=["c@d.example"], subject="s", text="t", message_id=long, reply_to=long
    )
    assert f"Message-ID: {long}\r\n".encode() in raw and f"In-Reply-To: {long}\r\n".encode() in raw


async def test_a_retry_after_a_lost_answer_sends_once(net: Net) -> None:
    """The server took the message and the connection dropped: doubt, and every retry says the same without
    sending it again."""
    net.smtps.drop_after_data = True
    mcp = mcp_of(net.runtime())
    result = await mcp.raw("send_message", send())
    assert result.is_error
    assert result.structured_content == {"in_doubt": {"reason": result.content[0].text}}  # type: ignore[union-attr]
    net.smtps.drop_after_data = False
    again = await mcp.raw("send_message", send())
    assert again.is_error and "in_doubt" in (again.structured_content or {})
    assert len(net.smtps.accepted) == 1


async def test_a_retry_finds_the_copy_in_sent(net: Net) -> None:
    """The answer to the platform was lost and the server restarted: the sent folder answers."""
    first = await mcp_of(net.runtime()).call("send_message", **send())
    second = await mcp_of(net.runtime()).call("send_message", **send())
    assert second["message_id"] == first["message_id"]
    assert len(net.smtps.accepted) == 1
    assert len(net.box.folders["Sent"].messages) == 1


async def test_a_provider_that_files_its_own_copy_lifts_the_doubt_and_gets_no_second_one(net: Net) -> None:
    net.smtps.files_sent = True
    net.smtps.drop_after_data = True
    answer = await mcp_of(net.runtime()).call("send_message", **send())
    assert answer["sent"]
    assert len(net.box.folders["Sent"].messages) == 1


async def test_two_attempts_at_once_send_once(net: Net) -> None:
    mcp = mcp_of(net.runtime())
    first, second = await asyncio.gather(mcp.call("send_message", **send()), mcp.call("send_message", **send()))
    assert first == second
    assert len(net.smtps.accepted) == 1


async def test_a_caller_that_hangs_up_does_not_cut_the_send(net: Net) -> None:
    tools = net.runtime().tools
    call = asyncio.create_task(tools.send_message(**send()))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    call.cancel()
    await tools.send_message(**send())
    assert len(net.smtps.accepted) == 1


@pytest.mark.parametrize(
    ("command", "reply", "final"),
    [
        ("MAIL", "550 no", True),
        ("RCPT", "550 no such user", True),
        ("RCPT", "451 later", False),
        ("DATA", "554 no", True),
        (".", "552 too big", True),
        (".", "451 later", False),
    ],
)
async def test_a_refusal_is_not_a_doubt_and_leaves_the_retry_free(
    net: Net, command: str, reply: str, final: bool
) -> None:
    net.smtps.replies[command] = reply
    mcp = mcp_of(net.runtime())
    if final:
        result = await mcp.raw("send_message", send())
        assert result.is_error and not result.structured_content
    else:
        await mcp.unreachable("send_message", send())
    assert not net.smtps.accepted
    assert not net.box.folders["Sent"].messages
    del net.smtps.replies[command]
    assert (await mcp.call("send_message", **send()))["sent"]
    assert len(net.smtps.accepted) == 1


async def test_without_its_sent_folder_nothing_is_sent(net: Net) -> None:
    del net.box.folders["Sent"]
    assert "no folder" in await mcp_of(net.runtime()).error("send_message", **send())
    assert not net.smtps.accepted


async def test_a_reply_stays_in_its_thread_and_a_file_goes_with_it(net: Net) -> None:
    attachment = {
        "name": "quote.pdf",
        "media_type": "application/pdf",
        "content_base64": base64.b64encode(PDF).decode(),
    }
    mcp = mcp_of(net.runtime())
    answer = await mcp.call(
        "send_message", **send(reply_to_message="<m04@fake.example>", attachment=attachment, subject="Re: shelf")
    )
    assert answer["attachment_bytes"] == len(PDF)
    [message] = sent_messages(net)
    assert message["In-Reply-To"] == "<m04@fake.example>"
    assert message["References"].split() == ["<m01@fake.example>", "<m04@fake.example>"]
    [part] = message.iter_attachments()
    assert part.get_filename() == "quote.pdf" and part.get_content() == PDF


@pytest.mark.parametrize(
    "wrong",
    [
        {"to": ""},
        {"to": "not an address"},
        {"to": "a@client.example\r\nBcc: b@client.example"},
        {"to": ",".join(f"p{i}@client.example" for i in range(11))},
        {"subject": "x" * 501},
        {"reply_to_message": "<a@b> <c@d>"},
        {"reply_to_message": "<a@b>\r\nBcc: c@d.example"},
        {"text": " "},
        {"action_key": ""},
        {"attachment": {"name": "a", "media_type": "text/plain", "content_base64": "not base64!"}},
        {"attachment": {"artifact": "quote-pdf"}},
    ],
)
async def test_what_is_refused_before_anything_is_said(net: Net, wrong: dict[str, object]) -> None:
    assert await mcp_of(net.runtime()).error("send_message", **send(**wrong))
    assert not net.smtps.commands


async def test_a_subject_cannot_add_a_header(net: Net) -> None:
    await mcp_of(net.runtime()).call("send_message", **send(subject="Hello\r\nBcc: spy@unknown.example"))
    [message] = sent_messages(net)
    assert message["Bcc"] is None and message["Subject"] == "Hello Bcc: spy@unknown.example"


async def test_a_message_is_moved_once(net: Net) -> None:
    mcp = mcp_of(net.runtime())
    validity = (await mcp.call("list_messages", latest=True))["uid_validity"]
    first = await mcp.call("move_message", uid=8, folder="Archive", uid_validity=validity)
    assert await mcp.call("move_message", uid=8, folder="Archive", uid_validity=validity) == first
    assert 8 not in net.box.folders["INBOX"].messages and len(net.box.folders["Archive"].messages) == 1
    assert "numbered" in await mcp.error("move_message", uid=9, folder="Archive", uid_validity="1")
    assert "no message" in await mcp.error("move_message", uid=999, folder="Archive")
    assert "folder" in await mcp.error("move_message", uid=9, folder="Nowhere")
    assert 9 in net.box.folders["INBOX"].messages


async def test_a_server_without_move_is_asked_for_that_one_message_only(net: Net) -> None:
    net.imap.capabilities = "IMAP4rev1 UIDPLUS"
    await mcp_of(net.runtime()).call("move_message", uid=8, folder="Archive")
    assert 8 not in net.box.folders["INBOX"].messages
    assert "UID EXPUNGE 8" in net.imap.commands
    net.imap.capabilities = "IMAP4rev1"
    assert "neither" in await mcp_of(net.runtime()).error("move_message", uid=9, folder="Archive")
    assert 9 in net.box.folders["INBOX"].messages
