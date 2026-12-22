# SPDX-License-Identifier: Apache-2.0
"""The articles/articles@1 tools against a REAL dev.to account: opt-in, skipped without its variable.

    TRANIBOR_LIVE_ARTICLES_DEVTO_API_KEY=<the account's API key> uv run pytest tests/live -q

- The suite PUBLISHES NOTHING. It writes one unpublished draft titled "Automated check of an open-source connector
  (draft, never published)", seen by the account alone, then finds it again from a fresh process by that title.
  dev.to's API cannot delete an article: delete the draft by hand on dev.to once the run is read. A later run with the
  draft still there writes nothing new, which is itself the replay this suite proves.
- What it proves that the fake cannot: that the account's article list includes its drafts (`/articles/me/all`), that
  a replay from a process that remembers nothing finds the draft instead of writing a second one, and the shape of the
  article dev.to answers.
- `TRANIBOR_LIVE_REQUIRED=articles-devto` turns a missing variable into a failure.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

import pytest
from starlette.testclient import TestClient

from tranibor_articles_devto.app import build_app
from tranibor_articles_devto.config import Settings

from ..conftest import BASE, TOKEN, Mcp

TITLE = "Automated check of an open-source connector (draft, never published)"
BODY = "This draft was written by an automated check of a connector. It was never published; delete it at will."


def _env(name: str) -> str:
    return os.environ.get(f"TRANIBOR_LIVE_ARTICLES_DEVTO_{name}", "")


def _required() -> bool:
    wanted = {w.strip().lower() for w in os.environ.get("TRANIBOR_LIVE_REQUIRED", "").split(",")}
    return bool(wanted & {"articles-devto", "all"})


Process = Callable[[], AbstractContextManager[Mcp]]


@pytest.fixture
def process() -> Process:
    """A factory of fresh server processes on the real dev.to, each with nothing in memory."""
    if not _env("API_KEY"):
        message = "live dev.to test not configured: TRANIBOR_LIVE_ARTICLES_DEVTO_API_KEY"
        if _required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    env = {"TRANIBOR_SERVER_TOKEN": TOKEN, "DEVTO_API_KEY": _env("API_KEY")}

    @contextmanager
    def fresh() -> Iterator[Mcp]:
        settings = Settings.from_env(env)
        assert not settings.fake
        with TestClient(build_app(settings), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
            yield Mcp(http)

    return fresh


def test_a_draft_is_written_once_and_found_again_never_published(process: Process) -> None:
    with process() as mcp:
        mcp.call("get_provider")
        first = mcp.call("create_draft", action_key=f"live-{uuid.uuid4().hex[:10]}", title=TITLE, body_markdown=BODY)
        assert first["article"]["status"] == "draft"
    with process() as restarted:
        again = restarted.call(
            "create_draft", action_key=f"live-{uuid.uuid4().hex[:10]}", title=TITLE, body_markdown=BODY
        )
        assert again["created"] is False and again["article_id"] == first["article_id"]
        article = restarted.call("get_article", article_id=first["article_id"])["article"]
        assert article["status"] == "draft" and article["title"] == TITLE
        drafts = restarted.call("list_articles", status="draft", limit=50)["articles"]
        assert first["article_id"] in [a["article_id"] for a in drafts]
        restarted.call("get_article_stats", article_id=first["article_id"])
