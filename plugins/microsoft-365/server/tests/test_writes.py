# SPDX-License-Identifier: Apache-2.0
"""The writes of stage 4 (and, for the gates they share, stage 5's Teams message) on the fake tenant,
called over HTTP as the platform calls them (after an approval it handles itself): identity, delegation,
idempotency, typed errors, and what reached Graph."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient

from tranibor_microsoft_365.app import build_app
from tranibor_microsoft_365.config import Settings
from tranibor_microsoft_365.fake import (
    ALEX,
    CAMILLE,
    DESK,
    EXECUTIVE,
    INVOICE_BYTES,
    OTHER_SITE,
    SAM,
    SITE,
    STAGE_3,
    VENDOR,
)
from tranibor_microsoft_365.writes import MAX_FILE_BYTES, safe_folder, safe_name

from .conftest import BASE, NOW, PERSON, TOKEN, Mcp, clock

KEY = "action-0001-abcdef"
KEY_2 = "action-0002-abcdef"


def delegated(mapping: dict[str, list[str]]) -> Iterator[Mcp]:
    env = {
        "M365_FAKE": "1",
        "TRANIBOR_SERVER_TOKEN": TOKEN,
        "M365_DELEGATIONS": json.dumps(mapping),
    }  # gitleaks:allow - a setting
    app = build_app(Settings.from_env(env), clock=clock)
    with TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield Mcp(client)


@pytest.fixture
def desk_delegated() -> Iterator[Mcp]:
    """Camille may send as the shared desk, and nothing else."""
    yield from delegated({CAMILLE: [DESK]})


def posts(mcp: Mcp, suffix: str = "") -> list[httpx.Request]:
    return [r for r in mcp.fake.requests if r.method == "POST" and r.url.path.endswith(suffix)]


def sent_requests(mcp: Mcp) -> list[httpx.Request]:
    return posts(mcp, "/send")


def draft(mcp: Mcp, key: str = KEY, **arguments: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {"subject": "Quarterly review", "body": "Hello Alex.", "to": [ALEX]}
    return mcp.call("create_draft", action_key=key, **{**fields, **arguments})


WRITE_CALLS: dict[str, dict[str, Any]] = {
    "create_draft": {"action_key": KEY, "subject": "s", "body": "b", "to": [ALEX]},
    "send_draft": {"action_key": KEY, "draft_id": "d-1"},
    "draft_reply": {"action_key": KEY, "message_id": "m-invoice", "to": VENDOR, "text": "Hello."},
    "send_reply": {"action_key": KEY, "message_id": "m-invoice", "to": VENDOR, "text": "Hello."},
    "create_event": {"action_key": KEY, "subject": "s", "start": "2026-11-20T10:00:00Z", "end": "2026-11-20T11:00:00Z"},
    "update_event": {"action_key": KEY, "event_id": "ev-1", "subject": "s"},
    "save_attachment_to_site": {
        "action_key": KEY,
        "message_id": "m-invoice",
        "attachment_id": "att-invoice",
        "site_id": SITE,
        "folder_path": "Invoices",
    },
    "send_chat_message": {"action_key": KEY, "to": SAM, "text": "Hello Sam."},
}


# ─────────────────────────── identity and consent ───────────────────────────


@pytest.mark.parametrize("tool", sorted(WRITE_CALLS))
@pytest.mark.parametrize("person", [None, "", "Bearer", "two words"])
def test_without_a_persons_token_nothing_is_written_and_graph_never_called(
    mcp: Mcp, tool: str, person: str | None
) -> None:
    assert mcp.error(tool, person=person, **WRITE_CALLS[tool]).startswith("identity_unavailable: ")
    assert mcp.fake.requests == []


@pytest.mark.parametrize("tool", sorted(WRITE_CALLS))
def test_a_tenant_that_consented_to_stage_3_only_is_refused_every_write(mcp: Mcp, tool: str) -> None:
    error = mcp.error(tool, person=STAGE_3, **WRITE_CALLS[tool])
    assert error.startswith(("forbidden: ", "not_found: "))
    assert [r for r in mcp.fake.requests if r.method != "GET" and r.url.path.endswith(("/send", "/content"))] == []
    assert mcp.fake.mailboxes[CAMILLE].sent == []
    assert [r for r in posts(mcp, "/messages") if "/chats/" in r.url.path] == []
    assert mcp.fake.chat_messages_to(SAM) == []


def test_a_write_sends_the_persons_token_to_graph_and_nothing_else(mcp: Mcp) -> None:
    draft(mcp)
    mcp.call("create_event", **WRITE_CALLS["create_event"])
    assert mcp.fake.requests
    for request in mcp.fake.requests:
        assert request.headers["Authorization"] == f"Bearer {PERSON}"
        assert str(request.url).startswith("https://graph.microsoft.com/v1.0/")


@pytest.mark.parametrize("key", ["", "short", "has space in it", "x" * 129, "quote'quote-1234"])
@pytest.mark.parametrize("tool", sorted(WRITE_CALLS))
def test_every_write_refuses_a_missing_or_malformed_idempotency_key(mcp: Mcp, tool: str, key: str) -> None:
    error = mcp.error(tool, **{**WRITE_CALLS[tool], "action_key": key})
    assert error.startswith("invalid_arguments: ")
    assert [r for r in mcp.fake.requests if r.method != "GET"] == []


# ─────────────────────────── create_draft ───────────────────────────


def test_a_draft_is_made_in_the_persons_mailbox_and_nothing_is_sent(mcp: Mcp) -> None:
    result = draft(mcp, cc=[EXECUTIVE])
    assert (result["created"], result["already_sent"], result["mailbox"]) == (True, False, "me")
    assert (result["to"], result["cc"], result["subject"]) == ([ALEX], [EXECUTIVE], "Quarterly review")
    box = mcp.fake.mailboxes[CAMILLE]
    made = next(m for m in box.messages if m["id"] == result["draft_id"])
    assert made["isDraft"] is True and made["from"]["emailAddress"]["address"] == CAMILLE
    assert made["body"]["contentType"] == "text"
    assert box.sent == [] and sent_requests(mcp) == []


def test_the_same_key_twice_is_one_draft(mcp: Mcp) -> None:
    first, second = draft(mcp), draft(mcp)
    assert (first["created"], second["created"]) == (True, False)
    assert first["draft_id"] == second["draft_id"]
    assert len(posts(mcp, "/messages")) == 1
    assert draft(mcp, KEY_2)["draft_id"] != first["draft_id"]


def test_a_key_whose_draft_was_already_sent_makes_no_new_draft(mcp: Mcp) -> None:
    first = draft(mcp)
    mcp.call("send_draft", action_key=KEY_2, draft_id=first["draft_id"])
    again = draft(mcp)
    assert (again["created"], again["already_sent"]) == (False, True)
    assert len(mcp.fake.mailboxes[CAMILLE].sent) == 1


def test_a_draft_in_a_shared_mailbox_needs_graphs_rights_not_a_delegation(mcp: Mcp) -> None:
    result = draft(mcp, mailbox=DESK)
    assert result["mailbox"] == DESK
    assert [m["id"] for m in mcp.fake.mailboxes[DESK].messages] == [result["draft_id"]]
    assert mcp.fake.mailboxes[DESK].messages[0]["from"]["emailAddress"]["address"] == DESK
    assert draft(mcp, KEY_2, mailbox=EXECUTIVE)["mailbox"] == EXECUTIVE  # a delegated mailbox


def test_a_mailbox_the_person_has_no_rights_on_is_forbidden_by_graph(mcp: Mcp) -> None:
    assert mcp.error("create_draft", action_key=KEY, subject="s", body="b", to=[ALEX], mailbox=ALEX).startswith(
        "forbidden: "
    )


def test_naming_ones_own_address_is_ones_own_mailbox(mcp: Mcp) -> None:
    assert draft(mcp, mailbox=CAMILLE.upper())["mailbox"] == "me"
    assert next(iter(posts(mcp, "/messages"))).url.path == "/v1.0/me/messages"


@pytest.mark.parametrize(
    "arguments",
    [
        {"to": []},
        {"to": ["not an address"]},
        {"to": [f"a{i}@example.test" for i in range(21)]},
        {"cc": ["bad address"]},
        {"subject": ""},
        {"subject": "s" * 256},
        {"body": "   "},
        {"body": "b" * 100_001},
        {"mailbox": "no-address"},
    ],
)
def test_a_draft_is_refused_before_graph_when_its_arguments_are_wrong(mcp: Mcp, arguments: dict[str, Any]) -> None:
    fields: dict[str, Any] = {"subject": "s", "body": "b", "to": [ALEX], **arguments}
    assert mcp.error("create_draft", action_key=KEY, **fields).startswith("invalid_arguments: ")
    assert [r for r in mcp.fake.requests if r.method != "GET"] == []


# ─────────────────────────── send_draft ───────────────────────────


def test_a_draft_is_sent_whole_and_the_result_names_who_got_it(mcp: Mcp) -> None:
    made = draft(mcp, cc=[EXECUTIVE])
    result = mcp.call("send_draft", action_key=KEY_2, draft_id=made["draft_id"])
    assert (result["sent"], result["already_sent"], result["mailbox"]) == (True, False, "me")
    assert (result["subject"], result["to"], result["cc"]) == ("Quarterly review", [ALEX], [EXECUTIVE])
    box = mcp.fake.mailboxes[CAMILLE]
    assert [m["subject"] for m in box.sent] == ["Quarterly review"]
    assert all(m["id"] != made["draft_id"] for m in box.messages)
    assert len(sent_requests(mcp)) == 1


def test_sending_twice_with_the_same_key_sends_once(mcp: Mcp) -> None:
    made = draft(mcp)
    first = mcp.call("send_draft", action_key=KEY, draft_id=made["draft_id"])
    second = mcp.call("send_draft", action_key=KEY, draft_id=made["draft_id"])
    assert (first["already_sent"], second["already_sent"]) == (False, True)
    assert second["subject"] == "Quarterly review" and second["to"] == [ALEX]
    assert len(sent_requests(mcp)) == 1 and len(mcp.fake.mailboxes[CAMILLE].sent) == 1


def test_a_draft_that_does_not_exist_and_was_never_sent_is_not_found(mcp: Mcp) -> None:
    assert mcp.error("send_draft", action_key=KEY, draft_id="d-404").startswith("not_found: ")
    assert sent_requests(mcp) == []


def test_a_message_that_is_not_a_draft_is_not_sent(mcp: Mcp) -> None:
    error = mcp.error("send_draft", action_key=KEY, draft_id="m-invoice")
    assert error.startswith("invalid_arguments: ") and "not a draft" in error
    assert sent_requests(mcp) == []


@pytest.mark.parametrize("draft_id", ["", "a/b", "a b", "../x", "x" * 513, "a?b"])
def test_a_malformed_draft_id_is_refused_before_graph(mcp: Mcp, draft_id: str) -> None:
    assert mcp.error("send_draft", action_key=KEY, draft_id=draft_id).startswith("invalid_arguments: ")
    assert mcp.fake.requests == []


def test_sending_from_another_persons_mailbox_is_refused_without_an_explicit_delegation(mcp: Mcp) -> None:
    """Camille has Exchange's rights on the shared desk and on Jordan's mailbox: the server still refuses
    to send as them, before any request that could send, because nothing delegates them to her."""
    for owner in (DESK, EXECUTIVE):
        made = draft(mcp, f"key-for-{owner.split('@')[0]}", mailbox=owner)
        error = mcp.error("send_draft", action_key=KEY, draft_id=made["draft_id"], mailbox=owner)
        assert error.startswith("delegation_required: ") and owner in error
        assert mcp.fake.mailboxes[owner].sent == []
        assert [m["id"] for m in mcp.fake.mailboxes[owner].messages] == [made["draft_id"]]
    assert sent_requests(mcp) == []


def test_an_explicit_delegation_lets_the_desk_send_and_only_the_desk(desk_delegated: Mcp) -> None:
    mcp = desk_delegated
    made = draft(mcp, mailbox=DESK)
    result = mcp.call("send_draft", action_key=KEY_2, draft_id=made["draft_id"], mailbox=DESK)
    assert (result["sent"], result["mailbox"]) == (True, DESK)
    assert [m["subject"] for m in mcp.fake.mailboxes[DESK].sent] == ["Quarterly review"]
    # the delegation names the desk: Jordan's mailbox stays refused
    other = draft(mcp, "key-for-jordan", mailbox=EXECUTIVE)
    error = mcp.error("send_draft", action_key=KEY, draft_id=other["draft_id"], mailbox=EXECUTIVE)
    assert error.startswith("delegation_required: ")
    assert mcp.fake.mailboxes[EXECUTIVE].sent == []


def test_a_delegation_of_someone_else_is_not_this_persons(mcp: Mcp) -> None:
    for other in delegated({"sam.petit@example.test": [DESK], CAMILLE.replace("camille", "camil"): [DESK]}):
        made = draft(other, mailbox=DESK)
        error = other.error("send_draft", action_key=KEY, draft_id=made["draft_id"], mailbox=DESK)
        assert error.startswith("delegation_required: ")
        assert sent_requests(other) == []


def test_a_delegation_does_not_override_graphs_rights(mcp: Mcp) -> None:
    for other in delegated({CAMILLE: [ALEX]}):
        error = other.error("send_draft", action_key=KEY, draft_id="d-1", mailbox=ALEX)
        assert error.startswith("forbidden: ")
        assert sent_requests(other) == []


def test_a_draft_written_as_another_mailbox_is_not_sent_from_the_persons_own(mcp: Mcp) -> None:
    box = mcp.fake.mailboxes[CAMILLE]
    made = draft(mcp)
    next(m for m in box.messages if m["id"] == made["draft_id"])["from"] = {
        "emailAddress": {"name": "Jordan", "address": EXECUTIVE}
    }
    error = mcp.error("send_draft", action_key=KEY, draft_id=made["draft_id"])
    assert error.startswith("delegation_required: ") and EXECUTIVE in error
    assert sent_requests(mcp) == [] and box.sent == []


def test_delegations_that_are_not_an_object_of_lists_stop_the_server_from_starting() -> None:
    for raw in ("[1]", '{"a@b.test": "x"}', "not json"):
        with pytest.raises(ValueError, match="M365_DELEGATIONS"):
            env = {
                "M365_FAKE": "1",
                "TRANIBOR_SERVER_TOKEN": TOKEN,
                "M365_DELEGATIONS": raw,
            }  # gitleaks:allow - a setting
            Settings.from_env(env)
    assert Settings.from_env({"M365_FAKE": "1"}).delegations == {}


# ─────────────────────────── create_event, update_event ───────────────────────────


def test_an_event_carries_the_key_as_its_transaction_id_and_twice_is_one_event(mcp: Mcp) -> None:
    arguments = {
        "subject": "Planning",
        "start": "2026-11-20T10:00:00+01:00",
        "end": "2026-11-20T10:30:00+01:00",
        "attendees": [ALEX, SAM_UPPER],
        "location": "Room River",
        "body": "Agenda.",
    }
    first = mcp.call("create_event", action_key=KEY, **arguments)
    second = mcp.call("create_event", action_key=KEY, **arguments)
    assert first["event_id"] == second["event_id"]
    assert len(mcp.fake.mailboxes[CAMILLE].events) == 5 + 1  # the five seeded, one new
    sent = json.loads(posts(mcp, "/events")[0].content)
    assert sent["transactionId"] == KEY
    assert sent["start"] == {"dateTime": "2026-11-20T09:00:00", "timeZone": "UTC"}
    assert first["start"] == "2026-11-20T09:00:00Z" and first["end"] == "2026-11-20T09:30:00Z"
    assert first["attendees"] == [ALEX, SAM_UPPER.lower()] and first["invitations_sent_by_graph"] is True
    assert first["mailbox"] == "me" and first["subject"] == "Planning"


SAM_UPPER = "Sam.Petit@example.test"


def test_an_event_without_attendees_sends_no_invitation(mcp: Mcp) -> None:
    result = mcp.call("create_event", **WRITE_CALLS["create_event"])
    assert (result["attendees"], result["invitations_sent_by_graph"]) == ([], False)


@pytest.mark.parametrize(
    "arguments",
    [
        {"end": "2026-11-20T10:00:00Z"},
        {"end": "2026-11-20T09:00:00Z"},
        {"end": "2026-12-20T10:00:00Z"},
        {"start": "tomorrow"},
        {"subject": " "},
        {"attendees": ["nobody"]},
    ],
)
def test_an_event_is_refused_before_graph_when_its_arguments_are_wrong(mcp: Mcp, arguments: dict[str, Any]) -> None:
    fields = {**WRITE_CALLS["create_event"], **arguments}
    assert mcp.error("create_event", **fields).startswith("invalid_arguments: ")
    assert [r for r in mcp.fake.requests if r.method != "GET"] == []


def test_another_persons_calendar_needs_an_explicit_delegation(mcp: Mcp) -> None:
    fields = {**WRITE_CALLS["create_event"], "attendees": [ALEX], "mailbox": EXECUTIVE}
    error = mcp.error("create_event", **fields)
    assert error.startswith("delegation_required: ")
    assert posts(mcp, "/events") == [] and mcp.fake.mailboxes[EXECUTIVE].events == []
    error = mcp.error("update_event", action_key=KEY, event_id="ev-1", subject="x", mailbox=EXECUTIVE)
    assert error.startswith("delegation_required: ")
    assert [r for r in mcp.fake.requests if r.method == "PATCH"] == []


def test_a_delegated_calendar_is_written_in_the_delegators_box() -> None:
    for mcp in delegated({CAMILLE: [EXECUTIVE]}):
        made = mcp.call("create_event", **{**WRITE_CALLS["create_event"], "mailbox": EXECUTIVE})
        assert made["mailbox"] == EXECUTIVE
        assert [e["id"] for e in mcp.fake.mailboxes[EXECUTIVE].events] == [made["event_id"]]
        changed = mcp.call(
            "update_event", action_key=KEY_2, event_id=made["event_id"], subject="Moved", mailbox=EXECUTIVE
        )
        assert changed["subject"] == "Moved"
        assert mcp.fake.mailboxes[EXECUTIVE].events[0]["subject"] == "Moved"
        assert mcp.fake.mailboxes[CAMILLE].events[-1]["id"] != made["event_id"]


def test_an_event_is_updated_with_only_what_is_given_and_twice_is_the_same(mcp: Mcp) -> None:
    made = mcp.call("create_event", **{**WRITE_CALLS["create_event"], "attendees": [ALEX]})
    fields = {
        "action_key": KEY_2,
        "event_id": made["event_id"],
        "start": "2026-11-21T10:00:00Z",
        "end": "2026-11-21T11:00:00Z",
    }
    first, second = mcp.call("update_event", **fields), mcp.call("update_event", **fields)
    assert first == second | {"as_of": first["as_of"]}
    assert first["start"] == "2026-11-21T10:00:00Z" and first["subject"] == "s"
    patch = json.loads(next(r for r in mcp.fake.requests if r.method == "PATCH").content)
    assert set(patch) == {"start", "end"}


@pytest.mark.parametrize(
    "arguments",
    [{}, {"start": "2026-11-21T10:00:00Z"}, {"end": "2026-11-21T10:00:00Z"}, {"attendees": ["bad"]}],
)
def test_an_update_needs_something_coherent_to_change(mcp: Mcp, arguments: dict[str, Any]) -> None:
    error = mcp.error("update_event", action_key=KEY, event_id="ev-1", **arguments)
    assert error.startswith("invalid_arguments: ")
    assert [r for r in mcp.fake.requests if r.method != "GET"] == []


def test_updating_an_event_that_does_not_exist_is_not_found(mcp: Mcp) -> None:
    assert mcp.error("update_event", action_key=KEY, event_id="ev-404", subject="x").startswith("not_found: ")


# ─────────────────────────── save_attachment_to_site ───────────────────────────


def save(mcp: Mcp, key: str = KEY, **arguments: Any) -> dict[str, Any]:
    return mcp.call(
        "save_attachment_to_site", **{**WRITE_CALLS["save_attachment_to_site"], "action_key": key, **arguments}
    )


def test_a_file_attachment_is_saved_to_the_granted_site(mcp: Mcp) -> None:
    result = save(mcp, folder_path="Invoices/2026/11")
    assert (result["saved"], result["already_saved"]) == (True, False)
    assert result["path"] == "Invoices/2026/11/Invoice 2026-11.pdf" and result["size"] == len(INVOICE_BYTES)
    stored = mcp.fake.sites[SITE]["Invoices/2026/11/Invoice 2026-11.pdf"]
    assert stored["content"] == INVOICE_BYTES
    (put,) = [r for r in mcp.fake.requests if r.method == "PUT"]
    assert put.url.params["@microsoft.graph.conflictBehavior"] == "fail"


def test_the_same_key_twice_writes_the_file_once(mcp: Mcp) -> None:
    first, second = save(mcp), save(mcp)
    assert (first["already_saved"], second["already_saved"]) == (False, True)
    assert first["item_id"] == second["item_id"]
    assert len([r for r in mcp.fake.requests if r.method == "PUT"]) == 1


def test_a_different_file_at_the_same_path_is_a_conflict_and_nothing_is_replaced(mcp: Mcp) -> None:
    save(mcp)
    (stored,) = mcp.fake.sites[SITE].values()
    stored["size"] += 1  # another file now sits there
    assert (
        save(mcp, KEY_2)
        if False
        else mcp.error(
            "save_attachment_to_site", **{**WRITE_CALLS["save_attachment_to_site"], "action_key": KEY_2}
        ).startswith("conflict: ")
    )
    assert len([r for r in mcp.fake.requests if r.method == "PUT"]) == 1


def test_a_site_the_administrator_did_not_grant_is_forbidden(mcp: Mcp) -> None:
    error = mcp.error("save_attachment_to_site", **{**WRITE_CALLS["save_attachment_to_site"], "site_id": OTHER_SITE})
    assert error.startswith("forbidden: ")
    assert [r for r in mcp.fake.requests if r.method == "PUT"] == []


def test_only_a_file_attachment_is_saved(mcp: Mcp) -> None:
    error = mcp.error(
        "save_attachment_to_site", **{**WRITE_CALLS["save_attachment_to_site"], "attachment_id": "att-item"}
    )
    assert error.startswith("invalid_arguments: ") and "not a file" in error
    assert mcp.error(
        "save_attachment_to_site", **{**WRITE_CALLS["save_attachment_to_site"], "attachment_id": "att-none"}
    ).startswith("not_found: ")


def test_a_file_name_from_a_mail_cannot_climb_out_of_its_folder(mcp: Mcp) -> None:
    result = save(mcp, file_name="..\\..\\evil/../x.pdf")
    folder, name = result["path"].split("/")  # one folder, one name: no separator survived
    assert folder == "Invoices" and name not in ("", ".", "..") and "\\" not in name


@pytest.mark.parametrize(
    "arguments",
    [
        {"folder_path": "../up"},
        {"folder_path": "a/./b"},
        {"folder_path": "a\\b"},
        {"folder_path": "/".join(["d"] * 9)},
        {"folder_path": "a:b"},
        {"site_id": "root"},
        {"site_id": "../sites"},
        {"file_name": "..."},
        {"message_id": "a/b"},
    ],
)
def test_a_wrong_target_is_refused_before_graph(mcp: Mcp, arguments: dict[str, Any]) -> None:
    error = mcp.error("save_attachment_to_site", **{**WRITE_CALLS["save_attachment_to_site"], **arguments})
    assert error.startswith("invalid_arguments: ")
    assert mcp.fake.requests == []


def test_a_file_over_the_cap_is_refused(mcp: Mcp) -> None:
    import base64

    big = mcp.fake.mailboxes[CAMILLE].attachments["m-invoice"]["att-invoice"]
    big["contentBytes"] = base64.b64encode(b"x" * (MAX_FILE_BYTES + 1)).decode()
    error = mcp.error("save_attachment_to_site", **WRITE_CALLS["save_attachment_to_site"])
    assert error.startswith("invalid_arguments: ") and "larger" in error
    assert [r for r in mcp.fake.requests if r.method == "PUT"] == []


def test_the_sanitisers() -> None:
    assert safe_name('a/b\\c:d*e?f"g<h>i|j.pdf') == "a_b_c_d_e_f_g_h_i_j.pdf"
    assert safe_name("  .hidden.  ") == "hidden"
    assert safe_folder("/Invoices//2026/") == ["Invoices", "2026"]
    assert safe_folder("") == []
    with pytest.raises(Exception, match="folder_path"):
        safe_folder("a/../b")
    assert NOW.year == 2026
