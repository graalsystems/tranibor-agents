# SPDX-License-Identifier: Apache-2.0
"""The profile's seven tools on the fake dev.to. Every result is checked against the profile's own output schema
(`conftest.Mcp.call`)."""

from __future__ import annotations

import json

import pytest

from tranibor_articles_devto.fake import CANONICAL, DRAFT, PUBLISHED, REVOKED

from .conftest import KEY, Mcp, client

ORIGINAL = "https://boreal.example/blog/release-1-4"


def writes(mcp: Mcp) -> list[tuple[str, dict[str, object]]]:
    """The writes the server sent to dev.to: (method, the `article` body)."""
    return [(r.method, json.loads(r.content)["article"]) for r in mcp.fake.requests if r.method in ("POST", "PUT")]


def draft(mcp: Mcp, key: str = "k1", **extra: object) -> dict[str, object]:
    arguments: dict[str, object] = {
        "action_key": key,
        "title": "What 1.4 changes",
        "body_markdown": "# 1.4\n\nFaster plans.",
        "tags": ["opensource", "devops"],
        "canonical_url": ORIGINAL,
        **extra,
    }
    return mcp.call("create_draft", **arguments)


# ─── reads ───


def test_get_provider_names_the_account() -> None:
    with client({"DEVTO_ENTITY": "Boréal Conseil"}) as http:
        assert Mcp(http).call("get_provider") == {
            "instance": "devto",
            "provider": "dev.to",
            "account": "boreal",
            "entity": "Boréal Conseil",
        }


def test_the_account_s_articles_most_recent_first_and_by_status(mcp: Mcp) -> None:
    every = mcp.call("list_articles")
    assert [a["article_id"] for a in every["articles"]] == [str(DRAFT), str(PUBLISHED)]
    assert every["total"] == 2 and every["next_cursor"] is None
    assert "body_markdown" not in every["articles"][0]
    published = mcp.call("list_articles", status="published")["articles"]
    assert published == [
        {
            "article_id": str(PUBLISHED),
            "title": "Plans that explain themselves",
            "status": "published",
            "url": "https://dev.to/boreal/plans-that-explain-themselves-4k2p",
            "tags": ["opensource", "devops"],
            "canonical_url": CANONICAL,
            "published_at": "2026-12-10T08:00:00Z",
        }
    ]


def test_articles_are_paged_by_the_cursor_handed_back(mcp: Mcp) -> None:
    first = mcp.call("list_articles", limit=1)
    assert len(first["articles"]) == 1 and first["next_cursor"]
    second = mcp.call("list_articles", limit=1, cursor=first["next_cursor"])
    assert second["articles"][0]["article_id"] == str(PUBLISHED) and second["next_cursor"] is None
    assert mcp.error("list_articles", cursor="nope").startswith("refused: bad_cursor")


def test_a_draft_is_read_with_its_body(mcp: Mcp) -> None:
    """dev.to's public `GET /articles/{id}` does not serve a draft; the account's own list does."""
    article = mcp.call("get_article", article_id=str(DRAFT))["article"]
    assert article["status"] == "draft" and article["body_markdown"] == "Draft."
    assert "published_at" not in article


def test_an_unknown_or_malformed_id(mcp: Mcp) -> None:
    assert mcp.error("get_article", article_id="999999").startswith("not_found: ")
    before = len(mcp.fake.requests)
    assert mcp.error("get_article", article_id="../users").startswith("refused: invalid")
    assert len(mcp.fake.requests) == before


def test_the_figures_are_dev_to_s(mcp: Mcp) -> None:
    assert mcp.call("get_article_stats", article_id=str(PUBLISHED))["stats"] == {
        "article_id": str(PUBLISHED),
        "as_of": "2026-12-18T09:30:00Z",
        "views": 950,
        "reactions": 41,
        "comments": 3,
    }


def test_a_figure_dev_to_does_not_give_is_null(mcp: Mcp) -> None:
    del mcp.fake.articles[PUBLISHED]["page_views_count"]
    assert mcp.call("get_article_stats", article_id=str(PUBLISHED))["stats"]["views"] is None


# ─── create_draft ───


def test_a_draft_is_written_unpublished_with_its_canonical_address(mcp: Mcp) -> None:
    result = draft(mcp, cover_image_url="https://boreal.example/cover.png")
    assert result["created"] is True and result["article"]["status"] == "draft"
    [(method, body)] = writes(mcp)
    assert method == "POST"
    assert body == {
        "title": "What 1.4 changes",
        "body_markdown": "# 1.4\n\nFaster plans.",
        "published": False,
        "tags": ["opensource", "devops"],
        "canonical_url": ORIGINAL,
        "main_image": "https://boreal.example/cover.png",
    }


def test_the_same_action_key_never_writes_twice(mcp: Mcp) -> None:
    first = draft(mcp)
    again = draft(mcp)
    assert again == {**first, "created": False}
    assert len(writes(mcp)) == 1


def test_a_replay_after_a_restart_finds_the_article_at_its_canonical_address(mcp: Mcp) -> None:
    first = draft(mcp)
    mcp.http.app.state.runtime.articles.written.clear()  # type: ignore[attr-defined]  # a restarted process
    again = draft(mcp, title="A retitled replay")
    assert again["created"] is False and again["article_id"] == first["article_id"]
    assert len(writes(mcp)) == 1


def test_an_article_already_published_from_the_same_original_is_not_written_again(mcp: Mcp) -> None:
    result = draft(mcp, canonical_url=CANONICAL)
    assert result["created"] is False and result["article_id"] == str(PUBLISHED)
    assert writes(mcp) == []


def test_without_a_canonical_address_a_draft_of_the_same_title_is_the_replay(mcp: Mcp) -> None:
    result = mcp.call("create_draft", action_key="k9", title="Notes on 1.4", body_markdown="x")
    assert result["created"] is False and result["article_id"] == str(DRAFT)


@pytest.mark.parametrize(
    ("extra", "error"),
    [
        ({"title": "x" * 129}, "refused: too_long"),
        ({"tags": ["a", "b", "c", "d", "e"]}, "refused: too_many_tags"),
        ({"tags": ["Open-Source"]}, "refused: invalid"),
        ({"canonical_url": "http://boreal.example/a"}, "refused: invalid"),
        ({"cover_image_url": "javascript:alert(1)"}, "refused: invalid"),
        ({"title": "  "}, "refused: invalid"),
    ],
)
def test_a_draft_is_refused_before_anything_is_written(mcp: Mcp, extra: dict[str, object], error: str) -> None:
    arguments = {"action_key": "k2", "title": "T", "body_markdown": "B", **extra}
    assert mcp.error("create_draft", **arguments).startswith(error)
    assert writes(mcp) == []


def test_dev_to_s_429_is_rate_limited_and_never_retried(mcp: Mcp) -> None:
    mcp.fake.rate_limit_next = True
    assert mcp.error("create_draft", action_key="k3", title="T", body_markdown="B").startswith("rate_limited: ")
    assert len(writes(mcp)) == 1


def test_the_daily_ceiling_counts_drafts_and_publications() -> None:
    with client({"DEVTO_DAILY_WRITE_LIMIT": "2"}) as http:
        mcp = Mcp(http)
        article = draft(mcp)["article_id"]
        mcp.call("publish_article", action_key="p1", article_id=article)
        assert mcp.error("create_draft", action_key="k4", title="T", body_markdown="B").startswith("rate_limited: ")
        assert len(writes(mcp)) == 2


# ─── publish_article and its compensation ───


def test_a_draft_is_published_then_undone_to_a_draft(mcp: Mcp) -> None:
    article = str(draft(mcp)["article_id"])
    published = mcp.call("publish_article", action_key="p2", article_id=article)
    assert published["changed"] is True and published["article"]["status"] == "published"
    assert published["article"]["published_at"] == "2026-12-18T09:30:00Z"
    assert mcp.call("publish_article", action_key="p2", article_id=article)["changed"] is False
    assert mcp.call("unpublish_article", action_key="u2", article_id=article, reason="Publication undone.") == {
        "article_id": article,
        "changed": True,
    }
    assert mcp.call("unpublish_article", action_key="u2", article_id=article)["changed"] is False
    assert mcp.call("get_article", article_id=article)["article"]["status"] == "draft"
    assert [body for _, body in writes(mcp)][1:] == [{"published": True}, {"published": False}]


def test_the_reason_never_reaches_dev_to(mcp: Mcp) -> None:
    mcp.call("unpublish_article", action_key="u3", article_id=str(PUBLISHED), reason="a private reason")
    assert not any(b"a private reason" in (r.content or b"") + str(r.url).encode() for r in mcp.fake.requests)


def test_another_account_s_article_is_not_found(mcp: Mcp) -> None:
    for tool in ("publish_article", "unpublish_article"):
        assert mcp.error(tool, action_key="x", article_id="424242").startswith("not_found: "), tool
    assert writes(mcp) == []


# ─── the key ───


def test_a_revoked_key_says_so_and_leaks_nothing() -> None:
    with client({"DEVTO_API_KEY": REVOKED}) as http:
        error = Mcp(http).error("list_articles")
        assert error.startswith("refused: unauthorized") and REVOKED not in error


def test_every_call_carries_the_key_and_the_api_version_to_dev_to_only(mcp: Mcp) -> None:
    draft(mcp)
    for request in mcp.fake.requests:
        assert request.headers["api-key"] == KEY
        assert request.headers["Accept"] == "application/vnd.forem.api-v1+json"
        assert request.url.host == "dev.to" and request.url.scheme == "https"
