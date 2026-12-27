# SPDX-License-Identifier: Apache-2.0
"""The social/social@1 tools against REAL LinkedIn: opt-in, skipped without its variables. Reads by default.

    TRANIBOR_LIVE_SOCIAL_LINKEDIN_TOKEN=<a member's access token> uv run pytest tests/live -q

- The token is the member's, from the organisation's LinkedIn application: the two self-serve products are enough to
  publish as the member, the Community Management product adds their pages. Without a write variable the suite only
  READS: who the member is and which pages they administer (`list_authors`), and the provider's description.
- `TRANIBOR_LIVE_SOCIAL_LINKEDIN_WRITE_AUTHOR=<an author_id from list_authors>` also publishes ONE post as that
  author, saying it is an automated check, then deletes it (in a `finally`). Prefer a page you administer: a page's
  post is read back (text, figures, comments) and a replay from a fresh process finds it on the page; a member's post
  cannot be read through this API, and its replay is only safe within one process, so the suite replays it there.
- `TRANIBOR_LIVE_REQUIRED=social-linkedin` turns a missing variable into a failure.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

import pytest
from starlette.testclient import TestClient

from tranibor_social_linkedin.app import build_app
from tranibor_social_linkedin.config import Settings

from ..conftest import BASE, TOKEN, Mcp


def _env(name: str) -> str:
    return os.environ.get(f"TRANIBOR_LIVE_SOCIAL_LINKEDIN_{name}", "")


def _required() -> bool:
    wanted = {w.strip().lower() for w in os.environ.get("TRANIBOR_LIVE_REQUIRED", "").split(",")}
    return bool(wanted & {"social-linkedin", "all"})


Process = Callable[[], AbstractContextManager[Mcp]]


@pytest.fixture
def process() -> Process:
    """A factory of fresh server processes on real LinkedIn, each with nothing in memory."""
    if not _env("TOKEN"):
        message = "live LinkedIn test not configured: TRANIBOR_LIVE_SOCIAL_LINKEDIN_TOKEN"
        if _required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    env = {"TRANIBOR_SERVER_TOKEN": TOKEN}

    @contextmanager
    def fresh() -> Iterator[Mcp]:
        settings = Settings.from_env(env)
        assert not settings.fake
        with TestClient(build_app(settings), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
            yield Mcp(http)

    return fresh


def test_the_member_and_their_pages_are_read(process: Process) -> None:
    with process() as mcp:
        mcp.call("get_provider", person=None)
        authors = mcp.call("list_authors", person=_env("TOKEN"))["authors"]
    assert [a["kind"] for a in authors][:1] == ["person"]
    assert all(a["kind"] == "organization" for a in authors[1:])


def test_a_post_is_published_once_and_deleted(process: Process) -> None:
    author_id = _env("WRITE_AUTHOR")
    if not author_id:
        pytest.skip("writes not asked: TRANIBOR_LIVE_SOCIAL_LINKEDIN_WRITE_AUTHOR")
    person = _env("TOKEN")
    run = uuid.uuid4().hex[:10]
    text = f"Automated check of an open-source connector (run {run}). This post deletes itself within a minute."
    key = f"live-{run}"
    with process() as mcp:
        kinds = {a["author_id"]: a["kind"] for a in mcp.call("list_authors", person=person)["authors"]}
        assert author_id in kinds, f"{author_id} is not one of list_authors: {sorted(kinds)}"
        first = mcp.call("publish_post", person=person, action_key=key, author_id=author_id, text=text)
        assert first["created"] is True
        written = [first["post_id"]]
        try:
            same = mcp.call("publish_post", person=person, action_key=key, author_id=author_id, text=text)
            assert same["post_id"] == first["post_id"] and same["created"] is False
            if kinds[author_id] == "organization":
                with process() as restarted:
                    again = restarted.call(
                        "publish_post", person=person, action_key=key, author_id=author_id, text=text
                    )
                    if again["post_id"] not in written:
                        written.append(again["post_id"])
                    assert again["post_id"] == first["post_id"], "a replay from a fresh process posted again"
                    assert run in restarted.call("get_post", person=person, post_id=first["post_id"])["post"]["text"]
                    restarted.call("get_post_stats", person=person, post_id=first["post_id"])
                    restarted.call("list_comments", person=person, post_id=first["post_id"])
            else:
                assert mcp.error("get_post", person=person, post_id=first["post_id"]).startswith("not_supported: ")
        finally:
            for number, post_id in enumerate(written):
                mcp.call("delete_post", person=person, action_key=f"{key}-undo-{number}", post_id=post_id)
