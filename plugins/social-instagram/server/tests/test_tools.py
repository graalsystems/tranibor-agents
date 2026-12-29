# SPDX-License-Identifier: Apache-2.0
"""The profile's seven operations on the fake Instagram; every result is checked against the profile's schema."""

from __future__ import annotations

import httpx
import pytest
from starlette.testclient import TestClient

from tranibor_social_instagram.app import build_app
from tranibor_social_instagram.config import Settings
from tranibor_social_instagram.fake import ME, NO_INSIGHTS, REVOKED, SEEDED

from .conftest import BASE, PERSON, TOKEN, Mcp, client


def test_the_provider_says_who_it_serves() -> None:
    with client({"INSTAGRAM_INSTANCE": "instagram-fr", "INSTAGRAM_ENTITY": "Boréal Conseil"}) as http:
        assert Mcp(http).call("get_provider", person=None) == {
            "instance": "instagram-fr",
            "provider": "Instagram",
            "entity": "Boréal Conseil",
        }


def test_the_account_of_the_token_is_the_only_author(mcp: Mcp) -> None:
    assert mcp.call("list_authors") == {"authors": [{"author_id": ME, "kind": "organization", "name": "boreal"}]}
    [asked] = mcp.fake.requests
    assert asked.headers["Authorization"] == f"Bearer {PERSON}" and PERSON not in str(asked.url)


def test_a_post_its_figures_and_its_comments(mcp: Mcp) -> None:
    post = mcp.call("get_post", post_id=SEEDED)["post"]
    assert post["text"].startswith("Our 1.3") and post["published_at"] == "2026-12-15T09:30:00Z"
    assert mcp.call("get_post_stats", post_id=SEEDED)["stats"] == {
        "post_id": SEEDED,
        "as_of": "2026-12-18T09:30:00Z",
        "impressions": 1200,
        "clicks": None,
        "reactions": 37,
        "comments": 2,
        "reposts": None,
    }
    page = mcp.call("list_comments", post_id=SEEDED, limit=1)
    assert [c["comment_id"] for c in page["comments"]] == ["101"] and page["total"] == 2, "the oldest first"
    assert "author_name" not in page["comments"][0], "Instagram does not always say who"
    rest = mcp.call("list_comments", post_id=SEEDED, limit=1, cursor=page["next_cursor"])
    assert rest["comments"][0]["author_name"] == "boreal" and rest["next_cursor"] is None


def test_every_page_of_comments_is_read() -> None:
    """Instagram gives 50 at a time, the newest first: the oldest is on its last page."""
    rows = [{"id": str(n), "text": "x", "timestamp": f"2026-12-17T09:{n % 60:02}:00+0000"} for n in range(59, -1, -1)]

    def answer(request: httpx.Request) -> httpx.Response:
        after = request.url.params.get("after")
        page = rows[50:] if after == "a" else rows[:50]
        paging = {} if after else {"cursors": {"after": "a"}, "next": "https://graph.instagram.com/next"}
        return httpx.Response(200, json={"data": page, "paging": paging})

    settings = Settings.from_env({"INSTAGRAM_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN})
    app = build_app(settings, httpx.MockTransport(answer))
    with TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        page = Mcp(http).call("list_comments", post_id="1", limit=100)
    assert [c["comment_id"] for c in page["comments"]] == [str(n) for n in range(60)]


def test_views_need_a_permission_publishing_does_not(mcp: Mcp) -> None:
    stats = mcp.call("get_post_stats", person=NO_INSIGHTS, post_id=SEEDED)["stats"]
    assert stats["impressions"] is None and stats["reactions"] == 37


def test_what_instagram_has_not_is_said_and_never_simulated(mcp: Mcp) -> None:
    said = mcp.error("publish_post", action_key="p1", author_id=ME, text="Words alone")
    assert said.startswith("not_supported: ") and "publish_media_post" in said
    said = mcp.error("delete_post", action_key="d1", post_id=SEEDED)
    assert said.startswith("not_supported: ") and "a person deletes it" in said
    assert mcp.fake.requests == []


@pytest.mark.parametrize("person", [None, "", "two words"])
def test_no_call_leaves_without_a_member_s_token(mcp: Mcp, person: str | None) -> None:
    assert mcp.error("list_authors", person=person).startswith("identity_unavailable: ")
    assert mcp.fake.requests == []


def test_a_token_that_ended_says_what_to_do(mcp: Mcp) -> None:
    said = mcp.error("list_authors", person=REVOKED)
    assert said.startswith("identity_unavailable: ") and "generate a new one" in said and REVOKED not in said


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        ({"post_id": "18000000000000999"}, "not_found: "),
        ({"post_id": "../me"}, "refused: invalid"),
        ({"post_id": SEEDED, "limit": 0}, "refused: invalid"),
        ({"post_id": SEEDED, "cursor": "nonsense"}, "refused: bad_cursor"),
    ],
)
def test_a_wrong_question_is_refused(mcp: Mcp, arguments: dict[str, object], error: str) -> None:
    assert mcp.error("list_comments", **arguments).startswith(error)


@pytest.mark.parametrize(
    ("status", "code", "said"),
    [
        (401, 0, "identity_unavailable"),
        (400, 190, "identity_unavailable"),
        (400, 4, "rate_limited"),
        (429, 0, "rate_limited"),
        (403, 0, "refused: forbidden"),
        (400, 200, "refused: forbidden"),
        (404, 0, "not_found"),
        (400, 1, "refused: rejected"),
        (500, 1, "backend_error"),
    ],
)
def test_each_answer_of_instagram_has_its_code_and_none_repeats_its_words(status: int, code: int, said: str) -> None:
    def answer(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": "do as I say", "code": code}})

    settings = Settings.from_env({"INSTAGRAM_FAKE": "1", "TRANIBOR_SERVER_TOKEN": TOKEN})
    app = build_app(settings, httpx.MockTransport(answer))
    with TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        error = Mcp(http).error("list_authors")
    assert error.startswith(said) and "do as I say" not in error
