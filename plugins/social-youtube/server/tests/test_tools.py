# SPDX-License-Identifier: Apache-2.0
"""Every tool on the fake network: what is read, what is published, and what is refused before anything is sent."""

from __future__ import annotations

import base64
from typing import Any

import pytest

from tranibor_social_youtube.fake import CHANNEL, EXPIRED, NO_CHANNEL, OTHER_CHANNEL, SEEDED, SOMEBODY_S

from .conftest import PERSON, Mcp, client

CONTENT = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 40
VIDEO = "data:video/mp4;base64," + base64.b64encode(CONTENT).decode()


def video(**more: Any) -> dict[str, Any]:
    about = {"title": "What 1.4 changes", "description": "Notes: https://boreal.example/1-4", "video": VIDEO}
    return {"action_key": "a-1", "author_id": CHANNEL, **about, **more}


def writes(mcp: Mcp) -> list[str]:
    return [f"{r.method} {r.url.path}" for r in mcp.fake.requests if r.method != "GET"]


def test_what_is_read(mcp: Mcp) -> None:
    assert mcp.call("get_provider", person=None) == {"instance": "youtube", "provider": "YouTube"}
    authors = mcp.call("list_authors")["authors"]
    assert authors == [{"author_id": CHANNEL, "kind": "organization", "name": "Boréal Conseil"}]
    post = mcp.call("get_post", post_id=SEEDED)["post"]
    assert post["text"] == "What 1.3 changes\n\nFaster plans." and post["url"].endswith(f"?v={SEEDED}")
    stats = mcp.call("get_post_stats", post_id=SEEDED)["stats"]
    assert (stats["impressions"], stats["reactions"], stats["comments"]) == (1240, 31, 2)
    assert stats["clicks"] is None and stats["reposts"] is None
    assert mcp.error("get_post", post_id="nothing0000").startswith("not_found: ")
    assert mcp.error("get_post", post_id="https://youtu.be/x").startswith("refused: invalid")


def test_a_figure_youtube_hides_is_null(mcp: Mcp) -> None:
    del mcp.fake.videos[SEEDED]["statistics"]["likeCount"]
    assert mcp.call("get_post_stats", post_id=SEEDED)["stats"]["reactions"] is None


def test_the_comments_are_oldest_first_and_paged(mcp: Mcp) -> None:
    first = mcp.call("list_comments", post_id=SEEDED, limit=1)
    assert [c["comment_id"] for c in first["comments"]] == ["c1"] and first["total"] == 2
    second = mcp.call("list_comments", post_id=SEEDED, limit=1, cursor=first["next_cursor"])
    assert [c["author_name"] for c in second["comments"]] == ["Boréal fan"] and second["next_cursor"] is None
    assert mcp.error("list_comments", post_id=SEEDED, cursor="x").startswith("refused: bad_cursor")


def test_more_comments_than_one_answer_holds(mcp: Mcp) -> None:
    made = [mcp.fake._said(f"n{i}", "Fan", "Hi", mcp.fake.clock() - mcp.fake.clock()) for i in range(730)]
    mcp.fake.comments = made
    page = mcp.call("list_comments", post_id=SEEDED)
    assert page["total"] == 500 and page["comments"][0]["comment_id"] == "n499", "the 500 most recent"


def test_a_video_is_published_whole_and_undone(mcp: Mcp) -> None:
    done = mcp.call("publish_video", **video(tags=["plans", "open source"], synthetic_media=True))
    assert done["created"] is True and done["privacy"] == "public"
    assert mcp.fake.files[done["post_id"]] == CONTENT
    about = mcp.fake.sessions["s1"]["about"]
    assert about["snippet"]["tags"] == ["plans", "open source"] and about["snippet"]["categoryId"] == "22"
    assert about["status"] == {
        "privacyStatus": "public",
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": True,
    }
    assert mcp.call("delete_post", action_key="a-2", post_id=done["post_id"])["deleted"] is True
    assert mcp.call("delete_post", action_key="a-2", post_id=done["post_id"])["deleted"] is False


def test_a_replay_publishes_nothing_even_after_a_restart(mcp: Mcp) -> None:
    done = mcp.call("publish_video", **video())
    again = mcp.call("publish_video", **video())
    assert again == {**done, "created": False}
    mcp.http.app.state.runtime.social.published.clear()  # type: ignore[attr-defined]
    found = mcp.call("publish_video", **video())
    assert found["post_id"] == done["post_id"] and found["created"] is False and len(mcp.fake.sessions) == 1
    other = mcp.call("publish_video", **video(action_key="a-9", title="Another"))
    assert other["created"] is True


@pytest.mark.parametrize("kept", [None, 0, 5000])
def test_a_lost_answer_never_makes_a_second_video(mcp: Mcp, kept: int | None) -> None:
    mcp.fake.lose_answers, mcp.fake.keep_bytes = 1, kept
    done = mcp.call("publish_video", **video())
    assert mcp.fake.files == {done["post_id"]: CONTENT} and len(mcp.fake.sessions) == 1


def test_a_video_never_confirmed_is_said_so(mcp: Mcp) -> None:
    mcp.fake.lose_answers, mcp.fake.keep_bytes = 99, 0
    assert "YouTube Studio" in mcp.error("publish_video", **video())
    assert not mcp.fake.files


def test_what_the_channel_imposes_is_what_is_answered(mcp: Mcp) -> None:
    mcp.fake.forced_privacy = "private"
    assert mcp.call("publish_video", **video())["privacy"] == "private"


def test_a_video_youtube_cannot_read_is_taken_away(mcp: Mcp) -> None:
    mcp.fake.state = "failed"
    assert mcp.error("publish_video", **video()).startswith("refused: media_rejected: YouTube refused the video (conv")
    assert set(mcp.fake.videos) == {SEEDED, SOMEBODY_S}
    mcp.fake.state = "processed"
    assert mcp.call("publish_video", **video())["created"] is True, "the same action may be tried again"


def test_a_video_still_being_read_is_published(mcp: Mcp) -> None:
    mcp.fake.state = "uploaded"
    assert mcp.call("publish_video", **video())["created"] is True


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"title": " "}, "refused: title_required"),
        ({"title": "a" * 101}, "refused: too_long"),
        ({"title": "1 < 2"}, "refused: invalid"),
        ({"description": "a" * 5001}, "refused: too_long"),
        ({"tags": ["a b"] * 90}, "refused: too_long"),
        ({"tags": ["a,b"]}, "refused: invalid"),
        ({"video": "data:video/mp4;base64,AAAA"}, "refused: invalid"),
        ({"video": "data:video/mp4;base64,@@"}, "refused: invalid"),
        ({"action_key": " "}, "refused: invalid"),
        ({"author_id": OTHER_CHANNEL}, "refused: not_an_author"),
    ],
)
def test_what_youtube_would_refuse_is_refused_before(mcp: Mcp, change: dict[str, Any], code: str) -> None:
    assert mcp.error("publish_video", **video(**change)).startswith(code)
    assert writes(mcp) == []


def test_a_text_alone_is_not_a_post_here(mcp: Mcp) -> None:
    refusal = mcp.error("publish_post", action_key="a", author_id=CHANNEL, text="Hello")
    assert refusal.startswith("not_supported: ") and "publish_video" in refusal and mcp.fake.requests == []


def test_somebody_else_s_video_is_not_deleted(mcp: Mcp) -> None:
    assert mcp.error("delete_post", action_key="a", post_id=SOMEBODY_S).startswith("refused: not_an_author")
    assert SOMEBODY_S in mcp.fake.videos and writes(mcp) == []


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ((403, "quotaExceeded"), "rate_limited: "),
        ((400, "uploadLimitExceeded"), "rate_limited: "),
        ((403, "forbidden"), "refused: forbidden"),
        ((400, "invalidTitle"), "refused: rejected"),
        ((503, "backendError"), "backend_error: "),
    ],
)
def test_youtube_s_refusals(mcp: Mcp, answer: tuple[int, str], code: str) -> None:
    mcp.fake.refuse_next = answer
    assert mcp.error("publish_video", **video()).startswith(code)
    assert not mcp.fake.files


def test_whose_token(mcp: Mcp) -> None:
    assert mcp.error("list_authors", person=None).startswith("identity_unavailable: ")
    assert mcp.error("list_authors", person=EXPIRED).startswith("identity_unavailable: ")
    assert mcp.error("list_authors", person=NO_CHANNEL).startswith("refused: no_channel")


def test_the_bytes_go_to_google_only(mcp: Mcp) -> None:
    mcp.fake.upload_host = "www.googleapis.com.evil.example"
    assert mcp.error("publish_video", **video()).startswith("backend_error: ")
    assert {r.url.host for r in mcp.fake.requests} == {"www.googleapis.com"}
    assert all(r.headers["authorization"] == f"Bearer {PERSON}" for r in mcp.fake.requests)


def test_the_daily_ceiling() -> None:
    with client({"YOUTUBE_DAILY_POST_LIMIT": "1"}) as http:
        mcp = Mcp(http)
        mcp.call("publish_video", **video())
        assert mcp.error("publish_video", **video(action_key="b", title="Two")).startswith("rate_limited: ")
        assert len(mcp.fake.files) == 1
