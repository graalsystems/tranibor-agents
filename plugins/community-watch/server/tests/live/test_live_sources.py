# SPDX-License-Identifier: Apache-2.0
"""The four tools against the REAL sources (Hacker News through Algolia, GitHub): opt-in, skipped without its variable.

    TRANIBOR_LIVE_COMMUNITY_WATCH=1 uv run pytest tests/live -q
    TRANIBOR_LIVE_COMMUNITY_WATCH=1 TRANIBOR_LIVE_COMMUNITY_WATCH_GITHUB_TOKEN=... uv run pytest tests/live -q

- No account is needed: both sources are public. Without a GitHub token GitHub allows 60 calls an hour and 10
  searches a minute, enough for one run; the token also lets the discussion search run.
- Every result is checked against the output schema the descriptor declares, as the offline suite does.
- The queries name well-known projects, so a run that finds nothing means the client is wrong, not the world quiet.
- `TRANIBOR_LIVE_REQUIRED=community-watch` turns a missing variable into a failure.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator

import pytest
from starlette.testclient import TestClient

from tranibor_community_watch.app import build_app
from tranibor_community_watch.config import Settings

from ..conftest import BASE, TOKEN, Mcp


def _env(name: str = "") -> str:
    return os.environ.get("TRANIBOR_LIVE_COMMUNITY_WATCH" + (f"_{name}" if name else ""), "")


def _required() -> bool:
    wanted = {w.strip().lower() for w in os.environ.get("TRANIBOR_LIVE_REQUIRED", "").split(",")}
    return bool(wanted & {"community-watch", "all"})


@pytest.fixture
def live() -> Iterator[Mcp]:
    if _env() != "1":
        message = "live community-watch test not configured: TRANIBOR_LIVE_COMMUNITY_WATCH=1"
        if _required():
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    env = {"TRANIBOR_SERVER_TOKEN": TOKEN, "COMMUNITY_WATCH_OWN_ORGANISATIONS": "graalsystems"}
    if _env("GITHUB_TOKEN"):
        env["COMMUNITY_WATCH_GITHUB_TOKEN"] = _env("GITHUB_TOKEN")
    settings = Settings.from_env(env)
    assert not settings.fake
    with TestClient(build_app(settings), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        yield Mcp(http)


def test_hacker_news_stories_are_found_and_read(live: Mcp) -> None:
    found = live.call("search_hacker_news", query="kubernetes", kind="story", limit=5)
    assert found["hits"], found
    assert found["total"] >= len(found["hits"])
    story = found["hits"][0]
    assert story["link"] == f"https://news.ycombinator.com/item?id={story['id']}"
    thread = live.call("get_hacker_news_thread", item_id=story["id"])
    assert thread["id"] == story["id"]


def test_hacker_news_comments_are_found(live: Mcp) -> None:
    found = live.call("search_hacker_news", query="postgres", kind="comment", limit=5)
    assert found["hits"], found
    assert all(hit["text"] for hit in found["hits"])


def test_a_thread_with_comments_is_read_whole(live: Mcp) -> None:
    found = live.call("search_hacker_news", query="linux", kind="story", since=None, limit=20)
    busy = max(found["hits"], key=lambda hit: hit["comments"])
    assert busy["comments"] > 0, "no discussed story in a week of 'linux' stories"
    thread = live.call("get_hacker_news_thread", item_id=busy["id"])
    assert thread["top_comments"], thread
    assert thread["comment_count"] > 0


def test_github_mentions_are_found_outside_the_own_organisations(live: Mcp) -> None:
    found = live.call("github_mentions", query="kubernetes operator", kind="issue", limit=5)
    assert found["mentions"], found
    assert found["excluded_organisations"] == ["graalsystems"]
    for mention in found["mentions"]:
        assert mention["kind"] == "issue"
        assert not mention["repository"].startswith("graalsystems/")
        assert mention["url"] == f"https://github.com/{mention['repository']}/issues/{mention['number']}"


def test_github_pull_requests_are_found(live: Mcp) -> None:
    found = live.call("github_mentions", query="kubernetes operator", kind="pull_request", limit=5)
    assert found["mentions"], found
    assert {mention["kind"] for mention in found["mentions"]} == {"pull_request"}


def test_discussions_need_the_token(live: Mcp) -> None:
    if not _env("GITHUB_TOKEN"):
        assert "github_token" in live.error("github_mentions", query="kubernetes", kind="discussion")
        return
    found = live.call("github_mentions", query="kubernetes", kind="discussion", limit=5)
    assert found["mentions"], found


def test_repository_signals_are_the_public_figures(live: Mcp) -> None:
    found = live.call("repository_signals", repositories=["kubernetes/kubernetes", "graalsystems/tranibor"])
    by_name = {repo["repository"]: repo for repo in found["repositories"]}
    assert by_name["kubernetes/kubernetes"]["stars"] > 100_000
    assert "graalsystems/tranibor" in by_name


def test_a_name_finds_only_itself(live: Mcp) -> None:
    """Typo tolerance is off: every story found for a rare name mentions that name, none merely resembles it."""
    found = live.call("search_hacker_news", query="tranibor", kind="story", since=None, limit=20)
    for hit in found["hits"]:
        assert "tranibor" in json.dumps(hit).lower(), hit
