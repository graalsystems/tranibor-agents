# SPDX-License-Identifier: Apache-2.0
"""`publish_media_post` on the fake Instagram: the file at a signed address, a container, then the post; nothing public
before the last step, no second post on a replay, and no file left behind."""

from __future__ import annotations

import base64
import json
from datetime import timedelta
from typing import Any

import pytest

from tranibor_social_instagram import tools as tools_module
from tranibor_social_instagram.fake import ME, READ_ONLY

from .conftest import NOW, Mcp, client

JPEG = b"\xff\xd8\xff one"
MP4 = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 4
TOOL = "publish_media_post"


def file(content: bytes, media_type: str, **more: str) -> dict[str, str]:
    return {"file": f"data:{media_type};base64,{base64.b64encode(content).decode()}", **more}


IMAGE = file(JPEG, "image/jpeg", alt_text="The five questions")
REEL = file(MP4, "video/mp4")


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools_module, "ASK_EVERY_S", 0.001)
    monkeypatch.setattr(tools_module, "READY_WITHIN_S", 0.005)


def post(mcp: Mcp, media: list[dict[str, str]], key: str = "m1", text: str = "Five questions") -> dict[str, Any]:
    return mcp.call(TOOL, action_key=key, author_id=ME, text=text, media=media)


def failing(mcp: Mcp, media: list[dict[str, str]], key: str = "m1", **more: Any) -> str:
    return mcp.error(TOOL, **{"action_key": key, "author_id": ME, "text": "Five questions", "media": media, **more})


def bodies(mcp: Mcp, last: str) -> list[dict[str, Any]]:
    sent = [r for r in mcp.fake.requests if r.method == "POST" and r.url.path.endswith(f"/{ME}/{last}")]
    return [json.loads(r.content) for r in sent]


def test_an_image_is_published_with_its_description_and_its_file_deleted(mcp: Mcp) -> None:
    result = post(mcp, [IMAGE])
    [body] = bodies(mcp, "media")
    assert body["caption"] == "Five questions" and body["alt_text"] == "The five questions"
    assert body["image_url"].startswith("https://objects.boreal.example/instagram-media/") and "media_type" not in body
    [put] = [r for r in mcp.fake.requests if r.method == "PUT"]
    assert put.content == JPEG and "authorization" not in put.headers, "the member's token stays with Instagram"
    assert result["created"] is True and result["post"]["url"].endswith(f"/p/{result['post_id']}/")
    assert result["post"]["author_id"] == ME and mcp.fake.objects == {}


def test_a_carousel_keeps_the_order_of_its_images(mcp: Mcp) -> None:
    result = post(mcp, [file(JPEG, "image/jpeg", alt_text=f"page {n}") for n in range(1, 21)])
    *children, carousel = bodies(mcp, "media")
    assert len(children) == 20 and all(child["is_carousel_item"] is True for child in children)
    assert not any("caption" in child for child in children)
    assert carousel["media_type"] == "CAROUSEL" and carousel["caption"] == "Five questions"
    assert mcp.fake.posts[result["post_id"]]["shows"] == [f"page {n}" for n in range(1, 21)]
    assert mcp.fake.objects == {} and len(bodies(mcp, "media_publish")) == 1


def test_a_reel_is_published_once_instagram_has_read_it(mcp: Mcp) -> None:
    mcp.fake.slow = 2
    result = post(mcp, [REEL])
    [body] = bodies(mcp, "media")
    assert body["media_type"] == "REELS" and "video_url" in body
    assert mcp.fake.posts[result["post_id"]]["shows"] == ["REELS"] and mcp.fake.objects == {}


def test_a_video_still_being_read_publishes_nothing_and_the_replay_goes_on_from_there(mcp: Mcp) -> None:
    mcp.fake.slow = 10_000
    before = len(mcp.fake.posts)
    assert failing(mcp, [REEL]).startswith("backend_error: Instagram is still reading")
    assert len(mcp.fake.posts) == before and len(mcp.fake.objects) == 1, "Instagram still needs the file"
    [container] = mcp.fake.containers.values()
    container["left"] = 0
    assert post(mcp, [REEL])["created"] is True
    assert len(bodies(mcp, "media")) == 1 and mcp.fake.objects == {}


def test_a_replay_publishes_nothing(mcp: Mcp) -> None:
    first = post(mcp, [IMAGE])
    assert post(mcp, [IMAGE]) == {**first, "created": False}
    assert len(bodies(mcp, "media_publish")) == 1


def test_an_answer_that_was_lost_is_found_again(mcp: Mcp) -> None:
    mcp.fake.lose_next_answer = True
    result = post(mcp, [IMAGE])
    assert result["post_id"] in mcp.fake.posts and len(bodies(mcp, "media_publish")) == 1
    assert mcp.fake.objects == {}


def test_a_replay_after_the_call_itself_was_lost_asks_the_container(mcp: Mcp) -> None:
    """Published, then the process failed the call: the container says so, whatever Instagram answered."""
    mcp.fake.rate_limit_next = True
    assert failing(mcp, [IMAGE]).startswith("rate_limited: ")
    [(made, container)] = mcp.fake.containers.items()
    mcp.fake._write([ME, "media_publish"], "t", {"creation_id": made})
    assert container["state"] == "PUBLISHED"
    result = post(mcp, [IMAGE])
    assert result["created"] is False and result["post_id"] in mcp.fake.posts
    assert len(bodies(mcp, "media_publish")) == 1 and mcp.fake.objects == {}


def test_instagram_s_own_ceiling_publishes_nothing_and_a_replay_takes_the_same_container(mcp: Mcp) -> None:
    mcp.fake.rate_limit_next = True
    assert failing(mcp, [IMAGE]).startswith("rate_limited: ")
    assert post(mcp, [IMAGE])["created"] is True and len(bodies(mcp, "media")) == 1


def test_a_file_instagram_cannot_use_is_said_and_a_replay_starts_again(
    mcp: Mcp, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcp.fake, "_reads", lambda *_: False)
    assert failing(mcp, [IMAGE]).startswith("refused: media_rejected: Instagram could not use the file (ERROR 2207052)")
    assert failing(mcp, [IMAGE, IMAGE], "m2").startswith("refused: media_rejected")
    assert bodies(mcp, "media_publish") == [] and mcp.fake.objects == {}
    monkeypatch.undo()
    monkeypatch.setattr(tools_module, "ASK_EVERY_S", 0.001)
    assert post(mcp, [IMAGE])["created"] is True


def test_nothing_is_asked_of_instagram_when_the_store_refuses(mcp: Mcp) -> None:
    mcp.fake.store_refuses = True
    assert failing(mcp, [IMAGE]).startswith("backend_error: the media store refused a file with 403")
    assert bodies(mcp, "media") == []


@pytest.mark.parametrize(
    ("media", "more", "error"),
    [
        ([REEL, IMAGE], {}, "refused: invalid"),
        ([REEL, REEL], {}, "refused: invalid"),
        ([file(b"\x89PNG\r\n\x1a\n", "image/jpeg")], {}, "refused: invalid"),
        ([file(JPEG + bytes(8 * 1024 * 1024), "image/jpeg")], {}, "refused: invalid"),
        ([{**REEL, "alt_text": "x"}], {}, "refused: invalid"),
        ([{**IMAGE, "alt_text": "x" * 1001}], {}, "refused: too_long"),
        ([{"file": "data:image/jpeg;base64,***"}], {}, "refused: invalid"),
        ([IMAGE], {"text": " "}, "refused: invalid"),
        ([IMAGE], {"text": "x" * 2201}, "refused: too_long"),
        ([IMAGE], {"text": "#a " * 31}, "refused: invalid"),
        ([IMAGE], {"text": "@a " * 21}, "refused: invalid"),
        ([IMAGE], {"action_key": " "}, "refused: invalid"),
    ],
)
def test_what_instagram_would_not_take_is_refused_before_anything_is_sent(
    mcp: Mcp, media: list[dict[str, str]], more: dict[str, str], error: str
) -> None:
    assert failing(mcp, media, **more).startswith(error)
    assert mcp.fake.requests == []


@pytest.mark.parametrize("wrong", [{"file": "artifact:deck@1"}, {"file": "data:image/png;base64,AAAA"}])
def test_a_value_that_is_no_file_is_refused_by_the_schema_without_repeating_it(mcp: Mcp, wrong: dict[str, str]) -> None:
    said = failing(mcp, [wrong])
    assert "pattern" in said and wrong["file"] not in said


def test_only_the_account_of_the_token_publishes_and_only_with_the_permission(mcp: Mcp) -> None:
    assert failing(mcp, [IMAGE], author_id="17841400000000002").startswith("refused: not_an_author")
    assert mcp.fake.objects == {} and not [r for r in mcp.fake.requests if r.method == "PUT"]
    assert failing(mcp, [IMAGE], person=READ_ONLY).startswith("refused: forbidden")
    assert mcp.fake.objects == {}, "the file does not outlive the refusal"


def test_the_daily_ceiling_holds_until_the_next_day() -> None:
    today = [NOW]
    with client({"INSTAGRAM_DAILY_POST_LIMIT": "1"}, at=lambda: today[0]) as http:
        mcp = Mcp(http)
        post(mcp, [IMAGE])
        assert failing(mcp, [IMAGE], "m2").startswith("rate_limited: ") and len(bodies(mcp, "media")) == 1
        today[0] = NOW + timedelta(days=1)
        assert post(mcp, [IMAGE], "m2")["created"] is True


def test_a_file_as_heavy_as_the_platform_sends_goes_through(mcp: Mcp) -> None:
    heavy = MP4 + bytes(32 * 1024 * 1024 - len(MP4))
    post(mcp, [file(heavy, "video/mp4")])
    [put] = [r for r in mcp.fake.requests if r.method == "PUT"]
    assert put.content == heavy
