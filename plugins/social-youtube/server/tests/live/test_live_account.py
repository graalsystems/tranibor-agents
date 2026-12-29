# SPDX-License-Identifier: Apache-2.0
"""The server against REAL YouTube: opt-in, skipped without its variables. Reads by default.

    TRANIBOR_LIVE_SOCIAL_YOUTUBE_TOKEN=<an access token with youtube.force-ssl> uv run pytest tests/live -q

- Without a write variable the suite only READS the channels of the account (`list_authors`).
- `TRANIBOR_LIVE_SOCIAL_YOUTUBE_WRITE_VIDEO=<path of a short MP4>` also publishes it ONCE as PRIVATE, replays it from a
  fresh process, reads it back, then deletes it (in a `finally`).
- `TRANIBOR_LIVE_REQUIRED=social-youtube` turns a missing variable into a failure.
"""

from __future__ import annotations

import base64
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from tranibor_social_youtube.app import build_app
from tranibor_social_youtube.config import Settings

from ..conftest import BASE, TOKEN, Mcp


def _env(name: str) -> str:
    return os.environ.get(f"TRANIBOR_LIVE_SOCIAL_YOUTUBE_{name}", "")


@pytest.fixture
def person() -> str:
    if not _env("TOKEN"):
        message = "live YouTube test not configured: TRANIBOR_LIVE_SOCIAL_YOUTUBE_TOKEN"
        if {w.strip() for w in os.environ.get("TRANIBOR_LIVE_REQUIRED", "").split(",")} & {"social-youtube", "all"}:
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    return _env("TOKEN")


@contextmanager
def process() -> Iterator[Mcp]:
    """A fresh server process on real YouTube, with nothing in memory."""
    settings = Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN})
    assert not settings.fake
    with TestClient(build_app(settings), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        yield Mcp(http)


def test_the_channels_are_read(person: str) -> None:
    with process() as mcp:
        assert mcp.call("list_authors", person=person)["authors"]


def test_a_private_video_is_published_once_and_deleted(person: str) -> None:
    if not _env("WRITE_VIDEO"):
        pytest.skip("writes not asked: TRANIBOR_LIVE_SOCIAL_YOUTUBE_WRITE_VIDEO")
    run = uuid.uuid4().hex[:10]
    file = "data:video/mp4;base64," + base64.b64encode(Path(_env("WRITE_VIDEO")).read_bytes()).decode()
    with process() as mcp:
        author = mcp.call("list_authors", person=person)["authors"][0]["author_id"]
        about = {"action_key": f"live-{run}", "author_id": author, "title": f"Automated check {run}", "video": file}
        first = mcp.call("publish_video", person=person, privacy="private", **about)
        written = {first["post_id"]}
        try:
            assert first["created"] is True and first["privacy"] == "private"
            with process() as restarted:
                again = restarted.call("publish_video", person=person, privacy="private", **about)
                written.add(again["post_id"])
                assert len(written) == 1, "a replay from a fresh process published again"
                assert run in restarted.call("get_post", person=person, post_id=first["post_id"])["post"]["text"]
                restarted.call("get_post_stats", person=person, post_id=first["post_id"])
        finally:
            for number, post_id in enumerate(written):
                mcp.call("delete_post", person=person, action_key=f"live-{run}-undo-{number}", post_id=post_id)
