# SPDX-License-Identifier: Apache-2.0
"""The social/social@1 tools against a REAL Mastodon account: opt-in, skipped without its variables.

    TRANIBOR_LIVE_SOCIAL_MASTODON_INSTANCE_URL=https://<instance> \\
    TRANIBOR_LIVE_SOCIAL_MASTODON_TOKEN=<an access token with read and write:statuses> \\
      uv run pytest tests/live -q

- Use a test account, or accept one short post on yours: the suite publishes ONE post that says it is an automated
  check, with the account's default visibility, reads it, replays the publication from a fresh process, then
  deletes it (in a `finally`). It never favourites, boosts, follows or replies.
- What it proves that the fake cannot: that the instance honours `Idempotency-Key` (a replay from a process that
  remembers nothing answers the first status instead of posting a second), and the shapes of status, context and
  account the client reads. Some Mastodon-compatible servers ignore the header: this suite is how to find out.
- `TRANIBOR_LIVE_REQUIRED=social-mastodon` turns a missing variable into a failure.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

import pytest
from starlette.testclient import TestClient

from tranibor_social_mastodon.app import build_app
from tranibor_social_mastodon.config import Settings

from ..conftest import BASE, TOKEN, Mcp


def _env(name: str) -> str:
    return os.environ.get(f"TRANIBOR_LIVE_SOCIAL_MASTODON_{name}", "")


def _required() -> bool:
    wanted = {w.strip().lower() for w in os.environ.get("TRANIBOR_LIVE_REQUIRED", "").split(",")}
    return bool(wanted & {"social-mastodon", "all"})


Process = Callable[[], AbstractContextManager[Mcp]]


@pytest.fixture
def process() -> Process:
    """A factory of fresh server processes on the real instance, each with nothing in memory."""
    missing = [n for n in ("INSTANCE_URL", "TOKEN") if not _env(n)]
    if missing:
        message = f"live Mastodon test not configured: TRANIBOR_LIVE_SOCIAL_MASTODON_{', '.join(missing)}"
        if _required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    env = {"TRANIBOR_SERVER_TOKEN": TOKEN, "MASTODON_INSTANCE_URL": _env("INSTANCE_URL")}

    @contextmanager
    def fresh() -> Iterator[Mcp]:
        settings = Settings.from_env(env)
        assert not settings.fake
        with TestClient(build_app(settings), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
            yield Mcp(http)

    return fresh


def test_a_post_is_published_once_read_and_deleted(process: Process) -> None:
    person = _env("TOKEN")
    run = uuid.uuid4().hex[:10]
    text = f"Automated check of an open-source connector (run {run}). This post deletes itself within a minute."
    with process() as mcp:
        [author] = mcp.call("list_authors", person=person)["authors"]
        assert author["kind"] == "person"
        key, author_id = f"live-{run}", author["author_id"]
        first = mcp.call("publish_post", person=person, action_key=key, author_id=author_id, text=text)
        assert first["created"] is True
    written = [first["post_id"]]
    try:
        with process() as restarted:
            again = restarted.call("publish_post", person=person, action_key=key, author_id=author_id, text=text)
            if again["post_id"] not in written:
                written.append(again["post_id"])
            assert again["post_id"] == first["post_id"], "the instance ignored Idempotency-Key: a second post exists"
            post = restarted.call("get_post", person=person, post_id=first["post_id"])["post"]
            assert run in post["text"]
            restarted.call("get_post_stats", person=person, post_id=first["post_id"])
            restarted.call("list_comments", person=person, post_id=first["post_id"])
    finally:
        with process() as mcp:
            for number, post_id in enumerate(written):
                mcp.call("delete_post", person=person, action_key=f"{key}-undo-{number}", post_id=post_id)
                assert mcp.error("get_post", person=person, post_id=post_id).startswith("not_found: ")
