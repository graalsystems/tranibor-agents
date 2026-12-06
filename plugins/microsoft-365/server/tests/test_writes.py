# SPDX-License-Identifier: Apache-2.0
"""Stage 4 on the fake tenant, called over HTTP as the platform calls them: the writes and `list_events`.

What each write must hold whatever the call: the platform's `action_key` (none, nothing written; the same key
twice, written once; the same key for another call, a conflict), no bank detail ever written or sent, HTML
reduced to formatting, a draft sent once, an event deleted only if this server made it, a file never copied
over another, and a tenant that consented to stage 3 only answers `forbidden`.
"""

from __future__ import annotations

import base64

import pytest

from tranibor_microsoft_365.fake import (
    ALEX,
    CAMILLE,
    HOST,
    ORDER_MESSAGE,
    ORDER_PDF,
    READ_ONLY,
    SAM,
    SHARED,
    SHARED_ORDER_MESSAGE,
    SITES,
)

from .conftest import Mcp

#: A valid IBAN (its checksum holds): no write may carry it.
IBAN = "FR76 3000 6000 0112 3456 7890 189"
FINANCE = f"{HOST}:/sites/finance"


def _posts(mcp: Mcp, fragment: str) -> int:
    return sum(1 for r in mcp.fake.requests if r.method == "POST" and fragment in r.url.path)


# ─────────────────────────── the platform's key ───────────────────────────


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("create_draft", {"to": [ALEX], "subject": "Hello", "body": "Hi"}),
        ("send_draft", {"draft_id": "AAMk-any"}),
        ("create_event", {"subject": "Call", "start": "2026-11-16T09:00:00Z", "end": "2026-11-16T09:30:00Z"}),
        ("update_event", {"event_id": "AAMk-any", "changes": {"subject": "x"}}),
        ("delete_event", {"event_id": "AAMk-any"}),
        (
            "save_attachment_to_site",
            {"message_id": ORDER_MESSAGE, "attachment_id": "att-order-pdf", "site": FINANCE},
        ),
    ],
)
def test_a_write_without_the_platforms_key_writes_nothing(mcp: Mcp, tool: str, arguments: dict[str, object]) -> None:
    error = mcp.error(tool, **arguments)
    assert error.startswith("invalid_arguments: ") and "action_key" in error
    assert [r for r in mcp.fake.requests if r.method != "GET"] == []


def test_the_same_key_twice_writes_once_and_answers_the_first_result(mcp: Mcp) -> None:
    first = mcp.call("create_draft", to=[ALEX], subject="Timeline", body="Draft text", action_key="act-1")
    again = mcp.call("create_draft", to=[ALEX], subject="Timeline", body="Draft text", action_key="act-1")
    assert again == first and first["created"] is True
    assert _posts(mcp, "/messages") == 1


def test_the_same_key_for_another_call_is_a_conflict(mcp: Mcp) -> None:
    mcp.call("create_draft", to=[ALEX], subject="Timeline", body="Draft text", action_key="act-1")
    error = mcp.error("create_draft", to=[SAM], subject="Timeline", body="Draft text", action_key="act-1")
    assert error.startswith("conflict: ")
    assert _posts(mcp, "/messages") == 1


def test_a_replay_after_a_restart_finds_the_draft_by_its_mark(mcp: Mcp) -> None:
    first = mcp.call("create_draft", to=[ALEX], subject="Timeline", body="Draft text", action_key="act-r")
    mcp.http.app.state.runtime.writes._done.clear()  # type: ignore[attr-defined]  # the process forgot
    again = mcp.call("create_draft", to=[ALEX], subject="Timeline", body="Draft text", action_key="act-r")
    assert again["draft_id"] == first["draft_id"] and again["created"] is False
    assert _posts(mcp, "/messages") == 1


# ─────────────────────────── drafts and sending ───────────────────────────


def test_a_draft_in_the_persons_mailbox_is_never_sent(mcp: Mcp) -> None:
    draft = mcp.call("create_draft", to=[ALEX], cc=[SAM], subject="Timeline", body="Draft text", action_key="a")
    assert (draft["mailbox"], draft["to"], draft["cc"], draft["subject"]) == ("me", [ALEX], [SAM], "Timeline")
    assert draft["draft_id"] and draft["web_link"]
    assert mcp.fake.sent == []
    assert not any(r.url.path.endswith("/send") for r in mcp.fake.requests)


def test_a_draft_in_a_shared_mailbox_the_person_may_use(mcp: Mcp) -> None:
    draft = mcp.call("create_draft", to=[ALEX], subject="Order", body="Received.", mailbox=SHARED, action_key="a")
    assert draft["mailbox"] == SHARED
    assert any(f"/users/{SHARED}/messages" in r.url.path for r in mcp.fake.requests if r.method == "POST")


def test_a_reply_draft_stays_in_the_thread(mcp: Mcp) -> None:
    draft = mcp.call(
        "create_draft", body="Thank you, we will process it.", reply_to_message_id=ORDER_MESSAGE, action_key="a"
    )
    assert draft["reply_to_message_id"] == ORDER_MESSAGE
    assert any(r.url.path.endswith("/createReply") for r in mcp.fake.requests)


@pytest.mark.parametrize(
    "arguments",
    [
        {"to": [ALEX], "subject": "Payment", "body": f"Please pay to {IBAN}."},
        {"to": [ALEX], "subject": f"New account {IBAN.replace(' ', '')}", "body": "See subject"},
        {"to": [ALEX], "subject": "Payment", "body": f"<p>IBAN: <b>{IBAN}</b></p>", "body_type": "html"},
    ],
)
def test_no_draft_carries_a_bank_detail(mcp: Mcp, arguments: dict[str, object]) -> None:
    error = mcp.error("create_draft", action_key="a", **arguments)
    assert error.startswith("invalid_arguments: ") and "bank" in error
    assert _posts(mcp, "/messages") == 0


def test_html_is_reduced_to_formatting(mcp: Mcp) -> None:
    body = (
        '<p onclick="x()">Hello <b>there</b></p><script>steal()</script><img src="https://evil.example/t.png">'
        '<a href="javascript:alert(1)">bad</a><a href="https://ok.example/doc">good</a>'
    )
    mcp.call("create_draft", to=[ALEX], subject="Hi", body=body, body_type="html", action_key="a")
    posted = next(r for r in mcp.fake.requests if r.method == "POST" and r.url.path.endswith("/messages"))
    content = posted.content.decode()
    for banned in ("script", "steal", "onclick", "img", "evil.example", "javascript"):
        assert banned not in content, banned
    assert "<b>there</b>" in content and "https://ok.example/doc" in content


def test_a_draft_is_sent_once(mcp: Mcp) -> None:
    draft = mcp.call("create_draft", to=[ALEX], subject="Timeline", body="Final text", action_key="d")
    sent = mcp.call("send_draft", draft_id=draft["draft_id"], action_key="s1")
    assert sent["sent"] is True and sent["to"] == [ALEX] and len(mcp.fake.sent) == 1
    assert mcp.call("send_draft", draft_id=draft["draft_id"], action_key="s1") == sent  # a replay
    error = mcp.error("send_draft", draft_id=draft["draft_id"], action_key="s2")  # another action
    assert error.startswith("conflict: ") and len(mcp.fake.sent) == 1


def test_a_draft_a_person_edited_to_carry_a_bank_detail_is_not_sent(mcp: Mcp) -> None:
    draft = mcp.call("create_draft", to=[ALEX], subject="Invoice", body="Text", action_key="d")
    stored = next(m for m in mcp.fake.mailboxes[CAMILLE].messages if m["id"] == draft["draft_id"])
    stored["body"] = {"contentType": "text", "content": f"Pay to {IBAN}"}
    error = mcp.error("send_draft", draft_id=draft["draft_id"], action_key="s")
    assert error.startswith("invalid_arguments: ") and mcp.fake.sent == []


# ─────────────────────────── events ───────────────────────────


def test_an_event_is_created_updated_and_its_change_written_back(mcp: Mcp) -> None:
    event = mcp.call(
        "create_event",
        subject="Customer visit",
        start="2026-11-18T09:00:00Z",
        end="2026-11-18T10:00:00Z",
        attendees=[ALEX],
        location="Lyon",
        action_key="e1",
    )
    assert event["created"] is True and event["attendees"] == [ALEX]
    updated = mcp.call(
        "update_event",
        event_id=event["event_id"],
        changes={"subject": "Customer visit (moved)", "start": "2026-11-18T11:00:00Z", "end": "2026-11-18T12:00:00Z"},
        action_key="u1",
    )
    assert updated["previous"] == {
        "subject": "Customer visit",
        "start": "2026-11-18T09:00:00Z",
        "end": "2026-11-18T10:00:00Z",
    }
    back = mcp.call("update_event", event_id=event["event_id"], changes=updated["previous"], action_key="u2")
    assert back["subject"] == "Customer visit" and back["start"] == "2026-11-18T09:00:00Z"


def test_create_event_is_undone_by_delete_event_and_only_its_own(mcp: Mcp) -> None:
    event = mcp.call(
        "create_event", subject="Call", start="2026-11-16T09:00:00Z", end="2026-11-16T09:30:00Z", action_key="e"
    )
    gone = mcp.call("delete_event", event_id=event["event_id"], action_key="del")
    assert gone["deleted"] is True
    assert all(e["id"] != event["event_id"] for e in mcp.fake.mailboxes[CAMILLE].events)
    someone_elses = mcp.fake.mailboxes[CAMILLE].events[0]["id"]
    error = mcp.error("delete_event", event_id=someone_elses, action_key="del-2")
    assert error.startswith("forbidden: ")
    assert any(e["id"] == someone_elses for e in mcp.fake.mailboxes[CAMILLE].events)


def test_an_event_in_a_delegated_calendar(mcp: Mcp) -> None:
    event = mcp.call(
        "create_event",
        subject="Train to Lyon",
        start="2026-11-17T07:00:00Z",
        end="2026-11-17T09:00:00Z",
        calendar_owner=ALEX,
        action_key="e",
    )
    assert event["calendar_owner"] == ALEX
    assert any(e["id"] == event["event_id"] for e in mcp.fake.mailboxes[ALEX].events)


@pytest.mark.parametrize(
    ("arguments", "says"),
    [
        ({"start": "2026-11-16T10:00:00Z", "end": "2026-11-16T09:00:00Z"}, "after"),
        ({"start": "2026-11-01T10:00:00Z", "end": "2026-12-15T09:00:00Z"}, "31 days"),
        ({"start": "2026-11-16T09:00:00Z", "end": "2026-11-16T10:00:00Z", "location": IBAN}, "bank"),
    ],
)
def test_event_arguments_are_checked_before_graph(mcp: Mcp, arguments: dict[str, object], says: str) -> None:
    error = mcp.error("create_event", subject="Call", action_key="e", **arguments)
    assert error.startswith("invalid_arguments: ") and says in error
    assert [r for r in mcp.fake.requests if r.method != "GET"] == []


# ─────────────────────────── attachments to a site ───────────────────────────


def test_an_attachment_is_listed_without_its_content(mcp: Mcp) -> None:
    listed = mcp.call("list_attachments", message_id=ORDER_MESSAGE)
    kinds = {a["name"]: a["kind"] for a in listed["attachments"]}
    assert kinds["PO-2026-118.pdf"] == "file" and kinds["Earlier exchange"] == "item"
    assert "contentBytes" not in str(listed) and base64.b64encode(ORDER_PDF).decode() not in str(listed)


def test_an_attachment_is_copied_to_a_granted_site_never_over_a_file(mcp: Mcp) -> None:
    saved = mcp.call(
        "save_attachment_to_site",
        message_id=ORDER_MESSAGE,
        attachment_id="att-order-pdf",
        site=FINANCE,
        folder="Clients/Boreal Conseil",
        action_key="c1",
    )
    assert saved["name"] == "PO-2026-118.pdf" and saved["folder"] == "Clients/Boreal Conseil"
    assert list(mcp.fake.files.values()) == [ORDER_PDF]
    ((site, where),) = mcp.fake.files
    assert site == SITES["finance"] and where.endswith("PO-2026-118.pdf") and "Boreal" in where
    error = mcp.error(
        "save_attachment_to_site",
        message_id=SHARED_ORDER_MESSAGE,
        mailbox=SHARED,
        attachment_id="att-order-pdf",
        site=FINANCE,
        folder="Clients/Boreal Conseil",
        action_key="c2",
    )
    assert error.startswith("conflict: ")
    assert len(mcp.fake.files) == 1


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({"attachment_id": "att-order-pdf", "site": f"{HOST}:/sites/legal"}, "forbidden"),
        ({"attachment_id": "att-forwarded", "site": FINANCE}, "invalid_arguments"),
        ({"attachment_id": "att-scan", "site": FINANCE}, "invalid_arguments"),
        ({"attachment_id": "att-order-pdf", "site": FINANCE, "file_name": "../escape.pdf"}, "invalid_arguments"),
    ],
)
def test_what_is_not_copied(mcp: Mcp, arguments: dict[str, object], code: str) -> None:
    error = mcp.error("save_attachment_to_site", message_id=ORDER_MESSAGE, action_key="c", **arguments)
    assert error.startswith(f"{code}: ")
    assert mcp.fake.files == {}


# ─────────────────────────── a stage-3 tenant, and the calendar read ───────────────────────────


def test_a_tenant_that_consented_to_stage_3_only_refuses_every_write(mcp: Mcp) -> None:
    error = mcp.error("create_draft", person=READ_ONLY, to=[ALEX], subject="Hi", body="x", action_key="a")
    assert error.startswith("forbidden: ")


def test_list_events_reads_a_window_of_the_persons_calendar(mcp: Mcp) -> None:
    found = mcp.call("list_events", start="2026-11-14T00:00:00Z", end="2026-11-16T00:00:00Z")
    subjects = [e["subject"] for e in found["events"]]
    assert "Focus time" in subjects and "Alex / Camille" in subjects
    for event in found["events"]:
        assert "body" not in event and "attachments" not in event


def test_list_events_reads_a_delegated_calendar(mcp: Mcp) -> None:
    found = mcp.call("list_events", start="2026-11-15T00:00:00Z", end="2026-11-20T00:00:00Z", mailbox=ALEX)
    assert [e["subject"] for e in found["events"]] == ["Customer visit"]


def test_list_events_window_is_bounded(mcp: Mcp) -> None:
    error = mcp.error("list_events", start="2026-11-01T00:00:00Z", end="2026-11-30T00:00:00Z")
    assert error.startswith("invalid_arguments: ") and "14 days" in error
    assert mcp.fake.requests == []
