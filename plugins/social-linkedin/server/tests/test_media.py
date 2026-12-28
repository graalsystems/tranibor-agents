# SPDX-License-Identifier: Apache-2.0
"""`publish_media_post` on the fake LinkedIn: the file first, the post after, and nothing public when one fails."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from tranibor_social_linkedin import media as media_module
from tranibor_social_linkedin.fake import MEMBER_ONLY, OTHER_PAGE, PAGE, PERSON, SELF_SERVE

from .conftest import Mcp, client

PNG = b"\x89PNG\r\n\x1a\n one"
JPEG = b"\xff\xd8\xff two"
PDF = b"%PDF-1.7 three pages"
MP4 = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 4


def file(content: bytes, media_type: str, **more: str) -> dict[str, str]:
    return {"file": f"data:{media_type};base64,{base64.b64encode(content).decode()}", **more}


IMAGE = file(PNG, "image/png", alt_text="The five questions")
DECK = file(PDF, "application/pdf", title="Five questions")
VIDEO = file(MP4, "video/mp4", title="It says done")


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media_module, "ASK_EVERY_S", 0.001)
    monkeypatch.setattr(media_module, "READY_WITHIN_S", 0.005)


def post(mcp: Mcp, media: list[dict[str, str]], author: str = PAGE, key: str = "m1", **more: Any) -> dict[str, Any]:
    return mcp.call("publish_media_post", action_key=key, author_id=author, text="Read (this)", media=media, **more)


def bodies(mcp: Mcp, path: str) -> list[dict[str, Any]]:
    return [json.loads(r.content) for r in mcp.fake.requests if r.method == "POST" and r.url.path == path]


def uploads(mcp: Mcp) -> list[Any]:
    return [r for r in mcp.fake.requests if r.method == "PUT"]


@pytest.mark.parametrize(
    ("sent", "content", "kind", "shown"),
    [
        (IMAGE, PNG, "image", {"altText": "The five questions"}),
        (DECK, PDF, "document", {"title": "Five questions"}),
        (VIDEO, MP4, "video", {"title": "It says done"}),
    ],
)
def test_a_file_is_sent_whole_and_the_post_shows_it(
    mcp: Mcp, sent: dict[str, str], content: bytes, kind: str, shown: dict[str, str]
) -> None:
    mcp.fake.part, mcp.fake.processing = 400, 2  # a video in three parts; a file still being read at first
    result = post(mcp, [sent])
    [body] = bodies(mcp, "/rest/posts")
    urn = body["content"]["media"]["id"]
    assert urn.startswith(f"urn:li:{kind}:") and mcp.fake.files[urn] == content
    assert body["content"] == {"media": {"id": urn, **shown}}
    assert body["commentary"] == "Read \\(this\\)" and result["post"]["text"] == "Read (this)"
    assert {("authorization" in r.headers) for r in uploads(mcp)} == {kind != "video"}
    assert post(mcp, [sent])["created"] is False and len(bodies(mcp, "/rest/posts")) == 1


def test_several_images_keep_their_order_and_their_descriptions(mcp: Mcp) -> None:
    post(mcp, [IMAGE, file(JPEG, "image/jpeg")])
    [body] = bodies(mcp, "/rest/posts")
    first, second = body["content"]["multiImage"]["images"]
    assert mcp.fake.files[first["id"]] == PNG and first["altText"] == "The five questions"
    assert mcp.fake.files[second["id"]] == JPEG and "altText" not in second


@pytest.mark.parametrize(("sent", "category"), [([IMAGE, IMAGE], "IMAGE"), ([VIDEO], "VIDEO")])
def test_an_ordinary_application_publishes_images_and_a_video_through_the_share_api(
    mcp: Mcp, sent: list[dict[str, str]], category: str
) -> None:
    assert post(mcp, sent, PERSON, person=SELF_SERVE)["created"] is True
    [body] = bodies(mcp, "/v2/ugcPosts")
    share = body["specificContent"]["com.linkedin.ugc.ShareContent"]
    assert share["shareMediaCategory"] == category and share["shareCommentary"] == {"text": "Read (this)"}
    assert [mcp.fake.files[m["media"]] for m in share["media"]] == [PNG, PNG] if category == "IMAGE" else [MP4]


def test_a_document_an_application_may_not_send_says_what_to_do_instead(mcp: Mcp) -> None:
    error = mcp.error(
        "publish_media_post", person=SELF_SERVE, action_key="m2", author_id=PERSON, text="x", media=[DECK]
    )
    assert error.startswith("not_supported: ") and "pages as images" in error
    assert bodies(mcp, "/v2/ugcPosts") == [] and uploads(mcp) == []


def test_an_application_that_may_not_read_a_file_s_state_still_publishes(mcp: Mcp) -> None:
    assert post(mcp, [IMAGE], PERSON, person=MEMBER_ONLY)["created"] is True


@pytest.mark.parametrize(
    ("media", "error"),
    [
        ([DECK, IMAGE], "refused: invalid"),
        ([VIDEO, VIDEO], "refused: invalid"),
        ([file(PDF, "application/pdf")], "refused: title_required"),
        ([file(b"<svg/>", "image/png")], "refused: invalid"),
        ([{**VIDEO, "alt_text": "x"}], "refused: invalid"),
        ([{**IMAGE, "alt_text": "x" * 4087}], "refused: too_long"),
        ([{"file": "data:image/png;base64,***"}], "refused: invalid"),
    ],
)
def test_files_linkedin_would_not_take_are_refused_before_anything_is_sent(
    mcp: Mcp, media: list[dict[str, str]], error: str
) -> None:
    before = len(mcp.fake.requests)
    said = mcp.error("publish_media_post", action_key="m3", author_id=PAGE, text="x", media=media)
    assert said.startswith(error)
    assert len(mcp.fake.requests) == before


@pytest.mark.parametrize("wrong", [{"file": "artifact:deck@1"}, {"file": "data:text/html;base64,AAAA"}])
def test_a_value_that_is_no_file_is_refused_by_the_schema_without_repeating_it(mcp: Mcp, wrong: dict[str, str]) -> None:
    said = mcp.error("publish_media_post", action_key="m3", author_id=PAGE, text="x", media=[wrong])
    assert "pattern" in said and wrong["file"] not in said


def test_nothing_is_published_when_linkedin_cannot_read_the_file(mcp: Mcp) -> None:
    def failing(key: str) -> str:
        return mcp.error("publish_media_post", action_key=key, author_id=PAGE, text="x", media=[VIDEO])

    mcp.fake.unreadable = True
    assert failing("m4").startswith("refused: media_rejected")
    mcp.fake.processing = 10_000
    assert failing("m5").startswith("backend_error: LinkedIn is still reading")
    assert bodies(mcp, "/rest/posts") == []


def test_a_file_and_the_token_go_to_linkedin_s_own_hosts_only(mcp: Mcp) -> None:
    mcp.fake.upload_host = "www.linkedin.com.evil.example"
    said = mcp.error("publish_media_post", action_key="m6", author_id=PAGE, text="x", media=[IMAGE])
    assert said.startswith("backend_error: ") and uploads(mcp) == []


def test_another_author_and_the_daily_ceiling_hold_here_too() -> None:
    with client({"LINKEDIN_DAILY_POST_LIMIT": "1"}) as http:
        mcp = Mcp(http)
        said = mcp.error("publish_media_post", action_key="m7", author_id=OTHER_PAGE, text="x", media=[IMAGE])
        assert said.startswith("refused: not_an_author")
        post(mcp, [IMAGE])
        said = mcp.error("publish_media_post", action_key="m8", author_id=PAGE, text="y", media=[IMAGE])
        assert said.startswith("rate_limited: ")


def test_the_same_words_over_a_file_are_another_post_on_the_page(mcp: Mcp) -> None:
    first = mcp.call("publish_post", action_key="m9", author_id=PAGE, text="Read (this)")
    second = post(mcp, [IMAGE], key="m10")
    assert second["created"] is True and second["post_id"] != first["post_id"]
    mcp.http.app.state.runtime.social.published.clear()  # type: ignore[attr-defined]  # a restarted process
    assert post(mcp, [IMAGE], key="m10") == {**second, "created": False}


def test_a_file_as_heavy_as_the_platform_sends_goes_through(mcp: Mcp) -> None:
    heavy = MP4 + bytes(32 * 1024 * 1024 - len(MP4))
    post(mcp, [file(heavy, "video/mp4")])
    assert heavy in mcp.fake.files.values()
