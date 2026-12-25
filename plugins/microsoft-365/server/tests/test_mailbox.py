# SPDX-License-Identifier: Apache-2.0
"""The person's own mailbox (`mailbox_reads`): listed, read as text within bounds, attachments named only."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient

from tranibor_microsoft_365.app import build_app
from tranibor_microsoft_365.config import Settings
from tranibor_microsoft_365.fake import CALENDAR_ONLY
from tranibor_microsoft_365.mailbox import plain_text

from .conftest import BASE, TOKEN, Mcp, clock


@pytest.fixture
def on() -> Iterator[Mcp]:
    env = {"M365_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN, "M365_MAILBOX_READS": "on"}
    app = build_app(Settings.from_env(env), clock=clock)
    with TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield Mcp(client)


@pytest.mark.parametrize(("tool", "arguments"), [("list_messages", {}), ("read_message", {"message_id": "m-invoice"})])
def test_off_by_default_and_nothing_reaches_graph(mcp: Mcp, tool: str, arguments: dict[str, Any]) -> None:
    assert mcp.error(tool, **arguments).startswith("forbidden: reading the mailbox is off")
    assert mcp.fake.requests == []


def test_the_inbox_is_listed_newest_first_with_snippets_only(on: Mcp) -> None:
    listed = on.call("list_messages", limit=2)
    first, second = listed["messages"]
    assert (first["id"], first["subject"]) == ("m-invoice", "Boréal Conseil invoice 2026-11")
    assert first["date"] > second["date"] and listed["truncated"]
    assert set(first) == {"id", "subject", "date", "sender", "is_read", "importance", "has_attachments", "snippet"}
    [request] = on.fake.requests
    assert request.url.path.endswith("/me/mailFolders/inbox/messages")
    assert "body," not in request.url.params["$select"]


def test_unread_only_and_since_are_asked_of_graph(on: Mcp) -> None:
    on.fake.mailboxes["camille.martin@example.test"].messages[0]["isRead"] = True
    listed = on.call("list_messages", unread_only=True, since="2026-11-13", limit=20)
    assert listed["messages"] and not any(m["is_read"] for m in listed["messages"])
    assert all(m["date"] >= "2026-11-13" for m in listed["messages"])
    query = on.fake.requests[0].url.params
    assert query["$filter"] == "receivedDateTime ge 2026-11-13T00:00:00Z and isRead eq false"
    assert query["$orderby"] == "receivedDateTime desc"


def test_a_search_is_one_quoted_phrase_without_filter_nor_order(on: Mcp) -> None:
    listed = on.call("list_messages", query='inv"oice\\', since="2026-11-01")
    query = on.fake.requests[0].url.params
    assert query["$search"] == '"inv oice"' and "$filter" not in query and "$orderby" not in query
    assert listed["messages"] == []
    assert [m["id"] for m in on.call("list_messages", query="invoice")["messages"]] == ["m-invoice"]


def test_a_message_is_read_as_text_and_its_attachments_are_named_not_fetched(on: Mcp) -> None:
    message = on.call("read_message", message_id="m-invoice")
    assert message["body"] == "Hello,\n\nThe invoice for November is attached & due on the 30th."
    assert message["next_offset"] is None
    assert message["attachments"][0] == {
        "name": "Invoice 2026-11.pdf",
        "content_type": "application/pdf",
        "size": message["attachments"][0]["size"],
        "inline": False,
    }
    read, attachments = on.fake.requests
    assert read.headers["Prefer"] == 'outlook.body-content-type="text"'
    assert "contentBytes" not in attachments.url.params["$select"]
    assert not any("/attachments/" in r.url.path for r in on.fake.requests)


def test_a_long_body_is_read_in_parts(on: Mcp) -> None:
    box = on.fake.mailboxes["camille.martin@example.test"]
    box.messages[0]["body"] = {"contentType": "text", "content": "a" * 700}
    message_id = box.messages[0]["id"]
    first = on.call("read_message", message_id=message_id, max_chars=500)
    assert (len(first["body"]), first["body_chars"], first["next_offset"]) == (500, 700, 500)
    rest = on.call("read_message", message_id=message_id, max_chars=500, offset=500)
    assert (len(rest["body"]), rest["next_offset"]) == (200, None)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("read_message", {"message_id": "../users/alex"}),
        ("read_message", {"message_id": "m-invoice", "max_chars": 100000}),
        ("list_messages", {"limit": 100}),
        ("list_messages", {"query": '""'}),
    ],
)
def test_what_is_out_of_bounds_is_refused_before_graph(on: Mcp, tool: str, arguments: dict[str, Any]) -> None:
    assert on.error(tool, **arguments).startswith("invalid_arguments")
    assert on.fake.requests == []


def test_without_the_mail_permission_the_answer_is_forbidden(on: Mcp) -> None:
    assert on.error("list_messages", person=CALENDAR_ONLY).startswith("forbidden")


def test_html_graph_sends_anyway_becomes_text() -> None:
    html = "<div>One<br>Two</div><style>x{}</style><table><tr><td>a</td><td>b</td></tr></table>&nbsp;"
    assert plain_text({"contentType": "html", "content": html}) == "One\nTwo\n\na b"
    assert plain_text(None) == ""
