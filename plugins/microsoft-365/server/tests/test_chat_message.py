# SPDX-License-Identifier: Apache-2.0
"""Stage 5's Teams message on the fake tenant, called over HTTP as the platform calls it (after an approval it
handles itself): one-to-one with one colleague of the person's own tenant, as the person, once."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tranibor_microsoft_365.errors import Failure
from tranibor_microsoft_365.fake import ALEX, CAMILLE, PARTNER, SAM, STAGE_4
from tranibor_microsoft_365.writes import MAX_CHAT_TEXT, Writes, chat_html

from .conftest import Mcp

KEY = "remind-2026-11-0001"
KEY_2 = "remind-2026-11-0002"
ALEX_CHAT = "19:alex-camille@unq.gbl.spaces"


def send(mcp: Mcp, key: str = KEY, **arguments: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {"to": ALEX, "text": "Could you file your timesheet for November?"}
    return mcp.call("send_chat_message", action_key=key, **{**fields, **arguments})


def posted(mcp: Mcp, path: str) -> list[httpx.Request]:
    return [r for r in mcp.fake.requests if r.method == "POST" and r.url.path == f"/v1.0{path}"]


def message_posts(mcp: Mcp) -> list[httpx.Request]:
    return [r for r in mcp.fake.requests if r.method == "POST" and r.url.path.endswith("/messages")]


def test_a_message_goes_to_the_existing_one_to_one_chat_as_the_person(mcp: Mcp) -> None:
    before = len(mcp.fake.chat_messages_to(ALEX))
    result = send(mcp)
    assert set(result) == {
        "source",
        "as_of",
        "chat_id",
        "message_id",
        "to",
        "sent_at",
        "already_sent",
        "idempotency_key",
    }
    assert result["chat_id"] == ALEX_CHAT
    assert result["to"] == ALEX
    assert result["already_sent"] is False
    assert result["idempotency_key"] == KEY
    assert result["sent_at"].startswith("2026-11-14T")
    assert len(mcp.fake.chat_messages_to(ALEX)) == before + 1

    (create,) = posted(mcp, "/chats")
    body = json.loads(create.content)
    assert body["chatType"] == "oneOnOne"
    assert [m["user@odata.bind"] for m in body["members"]] == [
        "https://graph.microsoft.com/v1.0/users('u-camille')",  # the person, by their own id: never someone else
        f"https://graph.microsoft.com/v1.0/users('{ALEX}')",
    ]
    assert {tuple(m["roles"]) for m in body["members"]} == {("owner",)}
    (message,) = message_posts(mcp)
    assert json.loads(message.content) == {
        "body": {"contentType": "html", "content": "Could you file your timesheet for November?"}
    }  # no mention, no attachment, nothing else


def test_a_colleague_without_a_chat_yet_gets_a_new_one_to_one_chat(mcp: Mcp) -> None:
    chats = len(mcp.fake.mailboxes[CAMILLE].chats)
    result = send(mcp, to=SAM, text="Hello Sam.")
    assert result["chat_id"] != ALEX_CHAT
    assert len(mcp.fake.mailboxes[CAMILLE].chats) == chats + 1
    assert [m["body"]["content"] for m in mcp.fake.chat_messages_to(SAM)] == ["Hello Sam."]
    again = send(mcp, KEY_2, to=SAM, text="And thank you.")
    assert again["chat_id"] == result["chat_id"]  # Graph returns the existing one-to-one chat


def test_line_breaks_are_kept_and_markup_is_text(mcp: Mcp) -> None:
    send(mcp, text="Line one\r\nLine <b>two</b> & three\n")
    (message,) = message_posts(mcp)
    assert json.loads(message.content)["body"]["content"] == "Line one<br>Line &lt;b&gt;two&lt;/b&gt; &amp; three<br>"


def test_the_same_message_replayed_is_sent_once(mcp: Mcp) -> None:
    first = send(mcp)
    second = send(mcp)
    assert second["already_sent"] is True
    assert second["message_id"] == first["message_id"]
    assert len(message_posts(mcp)) == 1


def test_a_replay_is_recognised_on_what_a_reader_sees_not_on_teams_markup(mcp: Mcp) -> None:
    """Teams may store the HTML otherwise (a `<p>` around it): the same visible text is the same message."""
    first = send(mcp, text="Two\nlines")
    for message in mcp.fake.chat_messages_to(ALEX):
        if message["id"] == first["message_id"]:
            message["body"]["content"] = "<p>Two<br/>lines</p>"
    assert send(mcp, text="Two\nlines")["already_sent"] is True
    assert len(message_posts(mcp)) == 1


def test_another_text_is_another_message(mcp: Mcp) -> None:
    send(mcp)
    send(mcp, KEY_2, text="And the expense report too.")
    assert len(message_posts(mcp)) == 2


def test_an_older_same_text_is_sent_again(mcp: Mcp) -> None:
    """Past the replay window the same text is a new message (a reminder of the next week)."""
    send(mcp)
    for message in mcp.fake.chat_messages_to(ALEX):
        message["createdDateTime"] = "2026-11-13T09:00:00Z"
    assert send(mcp, KEY_2)["already_sent"] is False
    assert len(message_posts(mcp)) == 2


def test_someone_unknown_to_the_directory_is_refused_and_nothing_is_sent(mcp: Mcp) -> None:
    error = mcp.error("send_chat_message", action_key=KEY, to="accounts@boreal-conseil.example", text="Hello")
    assert error.startswith("refused: ")
    assert "nothing was sent" in error
    assert message_posts(mcp) == []


def test_a_person_of_another_tenant_is_refused_even_when_graph_resolves_them(mcp: Mcp) -> None:
    error = mcp.error("send_chat_message", action_key=KEY, to=PARTNER, text="Hello Lou")
    assert error.startswith("refused: ")
    assert "another organisation" in error
    assert message_posts(mcp) == []
    assert mcp.fake.chat_messages_to(PARTNER) == []


def test_a_message_to_oneself_is_refused_before_graph_writes(mcp: Mcp) -> None:
    assert mcp.error("send_chat_message", action_key=KEY, to=CAMILLE.upper(), text="Note").startswith(
        "invalid_arguments: "
    )
    assert [r for r in mcp.fake.requests if r.method != "GET"] == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"to": ALEX, "text": ""},
        {"to": ALEX, "text": "   \n "},
        {"to": ALEX, "text": "x" * (MAX_CHAT_TEXT + 1)},
        {"to": f"{ALEX},{SAM}", "text": "Hello"},
        {"to": "Launch", "text": "Hello"},
        {"to": "19:launch@thread.v2", "text": "Hello"},
        {"to": "", "text": "Hello"},
    ],
)
def test_wrong_arguments_are_refused_before_graph(mcp: Mcp, arguments: dict[str, Any]) -> None:
    assert mcp.error("send_chat_message", action_key=KEY, **arguments).startswith("invalid_arguments: ")
    assert mcp.fake.requests == []


def test_the_longest_text_is_sent_whole(mcp: Mcp) -> None:
    send(mcp, text="y" * MAX_CHAT_TEXT)
    (message,) = message_posts(mcp)
    assert len(json.loads(message.content)["body"]["content"]) == MAX_CHAT_TEXT


def test_a_tenant_that_did_not_consent_to_stage_5_sends_nothing(mcp: Mcp) -> None:
    assert mcp.error("send_chat_message", person=STAGE_4, action_key=KEY, to=ALEX, text="Hi").startswith("forbidden: ")
    assert message_posts(mcp) == []


@pytest.mark.parametrize(
    "members",
    [
        [],
        [{"userId": "u-camille", "tenantId": "t"}],
        [{"userId": "u-alex", "tenantId": "t"}, {"userId": "u-sam", "tenantId": "t"}],
        [{"userId": "u-camille", "tenantId": "t"}, {"userId": "u-alex", "tenantId": "t"}, {"userId": "u-sam"}],
        [{"userId": "u-camille", "tenantId": "t"}, {"userId": "u-alex", "tenantId": "other"}],
        [{"userId": "u-camille", "tenantId": "t"}, {"userId": "u-alex"}],
        [{"userId": "u-camille"}, {"userId": "u-alex"}],
        [
            {"userId": "u-camille", "tenantId": "t"},
            {"@odata.type": "#microsoft.graph.anonymousGuestConversationMember", "userId": "x", "tenantId": "t"},
        ],
    ],
)
def test_only_the_person_and_one_colleague_of_their_tenant_pass(members: list[dict[str, Any]]) -> None:
    with pytest.raises(Failure, match=r"^refused: "):
        Writes._require_colleague(members, "u-camille", ALEX)


def test_the_person_and_a_colleague_pass() -> None:
    members = [{"userId": "u-camille", "tenantId": "t"}, {"userId": "u-alex", "tenantId": "t"}]
    Writes._require_colleague(members, "u-camille", ALEX)


def test_a_group_chat_answered_by_graph_is_refused(mcp: Mcp, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever Graph answers to a one-to-one request, a group is never written to."""
    real = mcp.fake._teams

    def as_a_group(request: httpx.Request, token: str, owner: str, path: str) -> httpx.Response:
        response = real(request, token, owner, path)
        if request.method == "POST" and path == "/chats":
            body = json.loads(response.content)
            return httpx.Response(201, json={**body, "chatType": "group"})
        return response

    monkeypatch.setattr(mcp.fake, "_teams", as_a_group)
    assert mcp.error("send_chat_message", action_key=KEY, to=ALEX, text="Hi").startswith("refused: ")
    assert message_posts(mcp) == []


def test_chat_html() -> None:
    assert chat_html("a\nb") == "a<br>b"
    assert chat_html("<script>&") == "&lt;script&gt;&amp;"
    assert chat_html('O\'Brien "quoted"') == 'O\'Brien "quoted"'
