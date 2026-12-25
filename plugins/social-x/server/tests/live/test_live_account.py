# SPDX-License-Identifier: Apache-2.0
"""The social/social@1 tools against REAL X: opt-in, skipped without its variables. Reads by default.

    TRANIBOR_LIVE_SOCIAL_X_TOKEN=<an account's OAuth 2.0 access token> uv run pytest tests/live -q

- The token is the account's, from the organisation's X app, with the scopes `tweet.read`, `tweet.write`,
  `users.read` and `offline.access`. X lets it live two hours. Every call is billed to the X developer account.
- Without the write variable the suite only READS: whose account it is (`list_authors`), and the provider's description.
- `TRANIBOR_LIVE_SOCIAL_X_WRITE=1` also publishes ONE post as that account, saying it is an automated check, replays it
  in the same process and from a fresh one, reads it, then deletes it (in a `finally`). Use a test account.
- `TRANIBOR_LIVE_REQUIRED=social-x` turns a missing variable into a failure.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

import pytest
from starlette.testclient import TestClient

from tranibor_social_x.app import build_app
from tranibor_social_x.config import Settings

from ..conftest import BASE, TOKEN, Mcp


def _env(name: str) -> str:
    return os.environ.get(f"TRANIBOR_LIVE_SOCIAL_X_{name}", "")


def _required() -> bool:
    wanted = {w.strip().lower() for w in os.environ.get("TRANIBOR_LIVE_REQUIRED", "").split(",")}
    return bool(wanted & {"social-x", "all"})


Process = Callable[[], AbstractContextManager[Mcp]]


@pytest.fixture
def process() -> Process:
    """A factory of fresh server processes on real X, each with nothing in memory."""
    if not _env("TOKEN"):
        message = "live X test not configured: TRANIBOR_LIVE_SOCIAL_X_TOKEN"
        if _required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)

    @contextmanager
    def fresh() -> Iterator[Mcp]:
        settings = Settings.from_env({"TRANIBOR_SERVER_TOKEN": TOKEN})
        assert not settings.fake
        with TestClient(build_app(settings), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
            yield Mcp(http)

    return fresh


def test_the_account_is_read(process: Process) -> None:
    with process() as mcp:
        mcp.call("get_provider", person=None)
        authors = mcp.call("list_authors", person=_env("TOKEN"))["authors"]
    assert [a["kind"] for a in authors] == ["person"]


def test_a_post_is_published_once_and_deleted(process: Process) -> None:
    if _env("WRITE") != "1":
        pytest.skip("writes not asked: TRANIBOR_LIVE_SOCIAL_X_WRITE=1")
    person = _env("TOKEN")
    run = uuid.uuid4().hex[:10]
    text = f"Automated check of an open-source connector (run {run}) & <this> post deletes itself within a minute."
    key = f"live-{run}"
    with process() as mcp:
        [author] = mcp.call("list_authors", person=person)["authors"]
        post = {"action_key": key, "author_id": author["author_id"], "text": text}
        first = mcp.call("publish_post", person=person, **post)
        written = [first["post_id"]]
        try:
            assert first["created"] is True
            same = mcp.call("publish_post", person=person, **post)
            assert same["post_id"] == first["post_id"] and same["created"] is False
            time.sleep(10)  # the time for the post to show on the account's timeline
            with process() as restarted:
                again = restarted.call("publish_post", person=person, **post)
                if again["post_id"] not in written:
                    written.append(again["post_id"])
                assert again["post_id"] == first["post_id"], "a replay from a fresh process posted again"
                assert restarted.call("get_post", person=person, post_id=first["post_id"])["post"]["text"] == text
                restarted.call("get_post_stats", person=person, post_id=first["post_id"])
                restarted.call("list_comments", person=person, post_id=first["post_id"])
        finally:
            for number, post_id in enumerate(written):
                mcp.call("delete_post", person=person, action_key=f"{key}-undo-{number}", post_id=post_id)
