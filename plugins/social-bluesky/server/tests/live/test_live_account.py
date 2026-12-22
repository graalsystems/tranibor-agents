# SPDX-License-Identifier: Apache-2.0
"""The social/social@1 tools against a REAL Bluesky account: opt-in, skipped without its variables.

    TRANIBOR_LIVE_SOCIAL_BLUESKY_HANDLE=<handle> TRANIBOR_LIVE_SOCIAL_BLUESKY_APP_PASSWORD=<app password> \\
      uv run pytest tests/live -q

- Use a test account, or accept one short post on yours: the suite publishes ONE post that says it is an automated
  check, reads it, replays the publication from a fresh process, then deletes it (in a `finally`). It never likes,
  follows, replies or reposts.
- What it proves that the fake cannot: that Bluesky accepts a record key derived from the action key and that a
  replay from another process finds the post instead of writing a second one (`createRecord` with that `rkey`).
- `TRANIBOR_LIVE_SOCIAL_BLUESKY_PDS_URL` points at another PDS than bsky.social.
- `TRANIBOR_LIVE_REQUIRED=social-bluesky` turns a missing variable into a failure.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

import pytest
from starlette.testclient import TestClient

from tranibor_social_bluesky.app import build_app
from tranibor_social_bluesky.config import Settings

from ..conftest import BASE, TOKEN, Mcp


def _env(name: str) -> str:
    return os.environ.get(f"TRANIBOR_LIVE_SOCIAL_BLUESKY_{name}", "")


def _required() -> bool:
    wanted = {w.strip().lower() for w in os.environ.get("TRANIBOR_LIVE_REQUIRED", "").split(",")}
    return bool(wanted & {"social-bluesky", "all"})


Process = Callable[[], AbstractContextManager[Mcp]]


@pytest.fixture
def process() -> Process:
    """A factory of fresh server processes on the real network, each with nothing in memory."""
    missing = [n for n in ("HANDLE", "APP_PASSWORD") if not _env(n)]
    if missing:
        message = f"live Bluesky test not configured: TRANIBOR_LIVE_SOCIAL_BLUESKY_{', '.join(missing)}"
        if _required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    env = {"TRANIBOR_SERVER_TOKEN": TOKEN}
    if _env("PDS_URL"):
        env["BLUESKY_PDS_URL"] = _env("PDS_URL")

    @contextmanager
    def fresh() -> Iterator[Mcp]:
        settings = Settings.from_env(env)
        assert not settings.fake
        with TestClient(build_app(settings), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
            yield Mcp(http)

    return fresh


def test_a_post_is_published_once_read_and_deleted(process: Process) -> None:
    person = (_env("HANDLE"), _env("APP_PASSWORD"))
    run = uuid.uuid4().hex[:10]
    text = f"Automated check of an open-source connector (run {run}). This post deletes itself within a minute."
    with process() as mcp:
        [author] = mcp.call("list_authors", person=person)["authors"]
        assert author["kind"] == "person"
        first = mcp.call(
            "publish_post", person=person, action_key=f"live-{run}", author_id=author["author_id"], text=text
        )
        assert first["created"] is True
    try:
        with process() as restarted:
            again = restarted.call(
                "publish_post", person=person, action_key=f"live-{run}", author_id=author["author_id"], text=text
            )
            assert again["post_id"] == first["post_id"] and again["created"] is False
            conflict = restarted.error(
                "publish_post", person=person, action_key=f"live-{run}", author_id=author["author_id"], text="Other."
            )
            assert conflict.startswith("conflict: ")
            post = restarted.call("get_post", person=person, post_id=first["post_id"])["post"]
            assert post["text"] == text
            restarted.call("get_post_stats", person=person, post_id=first["post_id"])
            restarted.call("list_comments", person=person, post_id=first["post_id"])
    finally:
        with process() as mcp:
            mcp.call("delete_post", person=person, action_key=f"live-{run}-undo", post_id=first["post_id"])
            assert mcp.error("get_post", person=person, post_id=first["post_id"]).startswith("not_found: ")
