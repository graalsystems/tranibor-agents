# SPDX-License-Identifier: Apache-2.0
"""`draft_reply` and `send_reply` on the fake tenant: the one recipient, each refusal, the replays."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tranibor_microsoft_365.fake import CAMILLE, VENDOR, FakeGraph
from tranibor_microsoft_365.writes import MAX_BODY, reply_body

from .conftest import Mcp

KEY = "reply-0001-abcdef"  # gitleaks:allow - made up
KEY_2 = "reply-0002-abcdef"  # gitleaks:allow - made up
BOTH = ["draft_reply", "send_reply"]
OTHER = "someone@fraud.example.test"


def arguments(**changed: Any) -> dict[str, Any]:
    return {"action_key": KEY, "message_id": "m-invoice", "to": VENDOR, "text": "Hello,\nPaid <today>.", **changed}


def writes(mcp: Mcp) -> list[str]:
    return [f"{r.method} {r.url.path.rsplit('/', 1)[-1]}" for r in mcp.fake.requests if r.method != "GET"]


def original(mcp: Mcp) -> dict[str, Any]:
    return next(m for m in mcp.fake.mailboxes[CAMILLE].messages if m["id"] == "m-invoice")


def recipients(message: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    to, cc, bcc = (
        [r["emailAddress"]["address"] for r in message[key]]
        for key in ("toRecipients", "ccRecipients", "bccRecipients")
    )
    return to, cc, bcc


def replies(mcp: Mcp) -> list[dict[str, Any]]:
    box = mcp.fake.mailboxes[CAMILLE]
    return [m for m in box.messages + box.sent if str(m["subject"]).startswith("RE: Bor")]


def fail_once(monkeypatch: pytest.MonkeyPatch, method: str, suffix: str) -> None:
    """The next `method` request whose path ends with `suffix` fails, as a call that dies there."""
    real = FakeGraph.__call__
    failed: list[bool] = []

    def flaky(self: FakeGraph, request: httpx.Request) -> httpx.Response:
        if not failed and request.method == method and request.url.path.endswith(suffix):
            failed.append(True)
            raise httpx.ConnectError("cut")
        return real(self, request)

    monkeypatch.setattr(FakeGraph, "__call__", flaky)


def test_a_reply_is_drafted_in_the_thread_to_the_sender_alone_and_nothing_is_sent(mcp: Mcp) -> None:
    original(mcp)["ccRecipients"] = [{"emailAddress": {"address": "alex.durand@example.test"}}]
    result = mcp.call("draft_reply", **arguments(to=VENDOR.upper()))
    assert (result["created"], result["already_sent"], result["mailbox"]) == (True, False, "me")
    assert (result["to"], result["cc"], result["subject"]) == ([VENDOR], [], f"RE: {original(mcp)['subject']}")
    (made,) = replies(mcp)
    assert made["isDraft"] is True and made["conversationId"] == "conv-invoice"
    assert recipients(made) == ([VENDOR], [], [])
    content = made["body"]["content"]
    assert content.index("Hello,<br>Paid &lt;today&gt;.") < content.index("<blockquote>")
    assert "The invoice for November" in content
    assert writes(mcp) == ["POST createReply", f"PATCH {result['draft_id']}"]


def test_a_reply_is_sent_to_the_sender_alone_and_kept_in_the_sent_items(mcp: Mcp) -> None:
    result = mcp.call("send_reply", **arguments())
    assert (result["sent"], result["already_sent"], result["to"], result["cc"]) == (True, False, [VENDOR], [])
    (left,) = mcp.fake.mailboxes[CAMILLE].sent
    assert recipients(left) == ([VENDOR], [], [])
    assert replies(mcp) == [left]
    assert [w.split()[0] for w in writes(mcp)] == ["POST", "PATCH", "PATCH", "POST"]


@pytest.mark.parametrize("tool", BOTH)
def test_an_address_that_is_not_the_sender_is_refused_and_nothing_written(mcp: Mcp, tool: str) -> None:
    error = mcp.error(tool, **arguments(to=OTHER))
    assert error.startswith("refused: ") and "comes from" in error
    assert writes(mcp) == []


@pytest.mark.parametrize("tool", BOTH)
@pytest.mark.parametrize("reply_to", [[OTHER], [VENDOR, OTHER], [""]])
def test_a_reply_to_that_differs_from_the_sender_is_refused(mcp: Mcp, tool: str, reply_to: list[str]) -> None:
    original(mcp)["replyTo"] = [{"emailAddress": {"address": a}} for a in reply_to]
    for to in (VENDOR, OTHER):
        assert mcp.error(tool, **arguments(to=to)).startswith("refused: ")
    assert writes(mcp) == []


def test_a_reply_to_that_is_the_sender_is_accepted(mcp: Mcp) -> None:
    original(mcp)["replyTo"] = [{"emailAddress": {"address": VENDOR.upper()}}]
    assert mcp.call("send_reply", **arguments())["to"] == [VENDOR]


@pytest.mark.parametrize("tool", BOTH)
@pytest.mark.parametrize(
    "changed",
    [{"to": "not an address"}, {"text": "  "}, {"text": "t" * (MAX_BODY + 1)}, {"message_id": "a/b"}],
)
def test_wrong_arguments_are_refused_before_graph(mcp: Mcp, tool: str, changed: dict[str, Any]) -> None:
    assert mcp.error(tool, **arguments(**changed)).startswith("invalid_arguments: ")
    assert mcp.fake.requests == []


@pytest.mark.parametrize("tool", BOTH)
def test_a_draft_and_an_unknown_message_are_not_replied_to(mcp: Mcp, tool: str) -> None:
    assert mcp.error(tool, **arguments(message_id="d-404")).startswith("not_found: ")
    original(mcp)["isDraft"] = True
    assert mcp.error(tool, **arguments()).startswith("invalid_arguments: ")
    assert writes(mcp) == []


def test_the_same_key_twice_is_one_reply_draft(mcp: Mcp) -> None:
    first, second = mcp.call("draft_reply", **arguments()), mcp.call("draft_reply", **arguments())
    assert (first["created"], second["created"]) == (True, False)
    assert first["draft_id"] == second["draft_id"] and second["to"] == [VENDOR]
    assert len(replies(mcp)) == 1
    mcp.call("send_draft", action_key=KEY_2, draft_id=first["draft_id"])
    again = mcp.call("draft_reply", **arguments())
    assert (again["created"], again["already_sent"]) == (False, True)
    assert len(replies(mcp)) == 1


def test_a_replay_after_the_send_sends_nothing(mcp: Mcp) -> None:
    mcp.call("send_reply", **arguments())
    before = writes(mcp)
    again = mcp.call("send_reply", **arguments())
    assert (again["already_sent"], again["to"]) == (True, [VENDOR])
    assert writes(mcp) == before and len(mcp.fake.mailboxes[CAMILLE].sent) == 1


@pytest.mark.parametrize(("method", "suffix"), [("PATCH", ""), ("POST", "/send")])
def test_a_replay_after_a_draft_that_was_not_sent_sends_that_one_draft(
    mcp: Mcp, monkeypatch: pytest.MonkeyPatch, method: str, suffix: str
) -> None:
    fail_once(monkeypatch, method, suffix)  # dies with the draft made: before its text, or before the send
    assert mcp.error("send_reply", **arguments()).startswith("upstream_error: ")
    (stranded,) = replies(mcp)
    stranded["ccRecipients"] = [{"emailAddress": {"address": OTHER}}]  # touched since: emptied again
    result = mcp.call("send_reply", **arguments())
    assert result["already_sent"] is False
    (left,) = replies(mcp)
    assert left["isDraft"] is False and recipients(left) == ([VENDOR], [], [])
    assert left["body"]["content"].count("Paid &lt;today&gt;.") == 1


def test_a_stranded_draft_is_not_sent_once_the_sender_check_fails(mcp: Mcp, monkeypatch: pytest.MonkeyPatch) -> None:
    fail_once(monkeypatch, "POST", "/send")
    mcp.error("send_reply", **arguments())
    before = writes(mcp)
    assert mcp.error("send_reply", **arguments(to=OTHER)).startswith("refused: ")
    assert writes(mcp) == before and mcp.fake.mailboxes[CAMILLE].sent == []


def test_the_text_goes_above_the_quote_whatever_graph_gives() -> None:
    assert reply_body("a<b", None) == {"contentType": "text", "content": "a<b"}
    assert reply_body("a<b", {"contentType": "text", "content": "> q"}) == {
        "contentType": "text",
        "content": "a<b\n\n> q",
    }
    html = reply_body("a<b", {"contentType": "html", "content": "<p>q</p>"})
    assert html == {"contentType": "html", "content": "<div>a&lt;b</div><br><p>q</p>"}
