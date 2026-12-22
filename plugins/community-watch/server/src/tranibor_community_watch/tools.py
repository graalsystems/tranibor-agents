# SPDX-License-Identifier: Apache-2.0
"""The four reads: Hacker News through Algolia, GitHub through its search and repository APIs.

Everything returned is written by strangers: titles, comments, issue bodies. It is returned as data, trimmed (a
comment or a body to 500 characters, HTML removed) and with the author's username only, never more about them.
Nothing is written anywhere: no vote, no comment, no star, no reply.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .config import GITHUB_URL, HN_URL, Settings
from .errors import Failure, refused
from .http import Http

EXCERPT = 500
MAX_HITS = 50
MAX_COMMENTS = 30
MAX_REPOSITORIES = 10
DEFAULT_DAYS = 7
MAX_DAYS = 365
_TAG = re.compile(r"<[^>]+>")
_REPOSITORY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def text_of(raw: Any, limit: int = EXCERPT) -> str:
    """HTML to plain text, trimmed to `limit` characters (an ellipsis says it was cut)."""
    value = str(raw or "")
    value = re.sub(r"<p>|<br\s*/?>", "\n", value, flags=re.I)
    value = html.unescape(_TAG.sub("", value)).strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Watch:
    def __init__(self, settings: Settings, http: Http, clock: Callable[[], datetime] | None = None) -> None:
        self.settings = settings
        self.http = http
        self.clock = clock or (lambda: datetime.now(UTC))

    # ─── arguments ───

    def _since(self, since: str | None) -> datetime:
        now = self.clock()
        if not since:
            return now - timedelta(days=DEFAULT_DAYS)
        try:
            parsed = (
                datetime.combine(date.fromisoformat(since), datetime.min.time(), tzinfo=UTC)
                if len(since) == 10
                else datetime.fromisoformat(since.replace("Z", "+00:00"))
            )
        except ValueError:
            raise refused("invalid", "`since` is a date (YYYY-MM-DD) or an RFC 3339 time") from None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        if parsed > now or parsed < now - timedelta(days=MAX_DAYS):
            raise refused("invalid", f"`since` is in the last {MAX_DAYS} days")
        return parsed

    @staticmethod
    def _query(query: str) -> str:
        query = (query or "").strip()
        if not 2 <= len(query) <= 100 or not query.isprintable() or '"' in query:
            raise refused("bad_query", "`query` is 2 to 100 printable characters, without double quotes")
        return query

    @staticmethod
    def _limit(limit: int, most: int = MAX_HITS) -> int:
        if not 1 <= limit <= most:
            raise refused("invalid", f"`limit` is 1 to {most}")
        return limit

    # ─── Hacker News ───

    async def search_hacker_news(
        self, query: str, since: str | None = None, kind: str = "story", limit: int = 20
    ) -> dict[str, Any]:
        query, start, limit = self._query(query), self._since(since), self._limit(limit)
        if kind not in ("story", "comment"):
            raise refused("invalid", "`kind` is story or comment")
        found = await self.http.call(
            "GET",
            f"{HN_URL}/search_by_date",
            params={
                "query": query,
                "tags": kind,
                "numericFilters": f"created_at_i>{int(start.timestamp())}",
                "hitsPerPage": str(limit),
                # Algolia tolerates typos by default: a watch on a name would report every near word.
                "typoTolerance": "false",
            },
        )
        hits = []
        for raw in (found.get("hits") or []) if isinstance(found, dict) else []:
            if not isinstance(raw, dict) or not str(raw.get("objectID") or "").isdigit():
                continue
            hit: dict[str, Any] = {
                "id": str(raw["objectID"]),
                "kind": kind,
                "author": str(raw.get("author") or ""),
                "created_at": str(raw.get("created_at") or ""),
                "link": f"https://news.ycombinator.com/item?id={raw['objectID']}",
            }
            if kind == "story":
                hit["title"] = text_of(raw.get("title"), 300)
                if raw.get("url"):
                    hit["url"] = str(raw["url"])
                if isinstance(raw.get("story_text"), str) and raw["story_text"]:
                    hit["text"] = text_of(raw["story_text"])
                hit["points"] = raw.get("points") if isinstance(raw.get("points"), int) else 0
                hit["comments"] = raw.get("num_comments") if isinstance(raw.get("num_comments"), int) else 0
            else:
                hit["text"] = text_of(raw.get("comment_text"))
                if raw.get("story_id") is not None:
                    hit["story_id"] = str(raw["story_id"])
                if raw.get("story_title"):
                    hit["story_title"] = text_of(raw.get("story_title"), 300)
            hits.append(hit)
        total = found.get("nbHits") if isinstance(found, dict) and isinstance(found.get("nbHits"), int) else len(hits)
        return {
            "query": query,
            "kind": kind,
            "since": _iso(start),
            "as_of": _iso(self.clock()),
            "total": total,
            "hits": hits,
        }

    async def get_hacker_news_thread(self, item_id: str) -> dict[str, Any]:
        item_id = (item_id or "").strip()
        if not item_id.isdigit() or len(item_id) > 12:
            raise refused("invalid", "`item_id` is a Hacker News item number")
        item = await self.http.call("GET", f"{HN_URL}/items/{item_id}")
        if not isinstance(item, dict):
            raise Failure("backend_error", "hn.algolia.com answered something that is not an item")

        def count(node: Any) -> int:
            children = node.get("children") if isinstance(node, dict) else None
            return sum(1 + count(c) for c in children or [] if isinstance(c, dict))

        top = [c for c in item.get("children") or [] if isinstance(c, dict) and c.get("text")]
        thread: dict[str, Any] = {
            "id": item_id,
            "kind": str(item.get("type") or "story"),
            "author": str(item.get("author") or ""),
            "created_at": str(item.get("created_at") or ""),
            "link": f"https://news.ycombinator.com/item?id={item_id}",
            "points": item.get("points") if isinstance(item.get("points"), int) else 0,
            "comment_count": count(item),
            "top_comments": [
                {
                    "id": str(c.get("id") or ""),
                    "author": str(c.get("author") or ""),
                    "text": text_of(c.get("text")),
                    "created_at": str(c.get("created_at") or ""),
                    "replies": count(c),
                }
                for c in top[:MAX_COMMENTS]
            ],
            "as_of": _iso(self.clock()),
        }
        if item.get("title"):
            thread["title"] = text_of(item["title"], 300)
        if item.get("url"):
            thread["url"] = str(item["url"])
        if item.get("text"):
            thread["text"] = text_of(item["text"])
        return thread

    # ─── GitHub ───

    def _github_headers(self) -> dict[str, str]:
        headers = dict(GITHUB_HEADERS)
        if self.settings.github_token is not None:
            headers["Authorization"] = f"Bearer {self.settings.github_token.get_secret_value()}"
        return headers

    async def github_mentions(
        self, query: str, since: str | None = None, kind: str = "any", limit: int = 20
    ) -> dict[str, Any]:
        query, start, limit = self._query(query), self._since(since), self._limit(limit)
        if kind not in ("any", "issue", "pull_request", "discussion"):
            raise refused("invalid", "`kind` is any, issue, pull_request or discussion")
        excluded = " ".join(f"-org:{o}" for o in self.settings.own_organisations)
        terms = f'"{query}" created:>={start.date().isoformat()} {excluded}'.strip()
        if kind == "discussion":
            return await self._discussions(query, terms, start, limit)
        if kind != "any":
            terms += " is:issue" if kind == "issue" else " is:pr"
        found = await self.http.call(
            "GET",
            f"{GITHUB_URL}/search/issues",
            params={"q": terms, "sort": "created", "order": "desc", "per_page": str(limit)},
            headers=self._github_headers(),
        )
        mentions = []
        for raw in (found.get("items") or []) if isinstance(found, dict) else []:
            if not isinstance(raw, dict):
                continue
            repository = str(raw.get("repository_url") or "").removeprefix(f"{GITHUB_URL}/repos/")
            mentions.append(
                {
                    "kind": "pull_request" if raw.get("pull_request") else "issue",
                    "repository": repository,
                    "number": raw.get("number") if isinstance(raw.get("number"), int) else 0,
                    "title": text_of(raw.get("title"), 300),
                    "author": str((raw.get("user") or {}).get("login") or ""),
                    "state": str(raw.get("state") or ""),
                    "comments": raw.get("comments") if isinstance(raw.get("comments"), int) else 0,
                    "created_at": str(raw.get("created_at") or ""),
                    "url": str(raw.get("html_url") or ""),
                    "excerpt": text_of(raw.get("body")),
                }
            )
        reported = found.get("total_count") if isinstance(found, dict) else None
        total = reported if isinstance(reported, int) else len(mentions)
        return self._mentions(query, kind, start, total, mentions)

    def _mentions(self, query: str, kind: str, start: datetime, total: int, rows: list[Any]) -> dict[str, Any]:
        return {
            "query": query,
            "kind": kind,
            "since": _iso(start),
            "as_of": _iso(self.clock()),
            "excluded_organisations": list(self.settings.own_organisations),
            "total": total,
            "mentions": rows,
        }

    async def _discussions(self, query: str, terms: str, start: datetime, limit: int) -> dict[str, Any]:
        if self.settings.github_token is None:
            raise refused(
                "not_supported",
                "GitHub searches discussions for an authenticated caller only: the connector has no `github_token`",
            )
        graphql = (
            "query($q: String!, $n: Int!) { search(query: $q, type: DISCUSSION, first: $n) { discussionCount "
            "nodes { ... on Discussion { number title url createdAt bodyText comments { totalCount } "
            "author { login } repository { nameWithOwner } } } } }"
        )
        found = await self.http.call(
            "POST",
            f"{GITHUB_URL}/graphql",
            headers=self._github_headers(),
            body={"query": graphql, "variables": {"q": terms, "n": limit}},
        )
        search = (found.get("data") or {}).get("search") if isinstance(found, dict) else None
        if not isinstance(search, dict):
            raise Failure("backend_error", "api.github.com answered a search without results")
        rows = []
        for node in search.get("nodes") or []:
            if not isinstance(node, dict) or not node.get("url"):
                continue
            rows.append(
                {
                    "kind": "discussion",
                    "repository": str((node.get("repository") or {}).get("nameWithOwner") or ""),
                    "number": node.get("number") if isinstance(node.get("number"), int) else 0,
                    "title": text_of(node.get("title"), 300),
                    "author": str((node.get("author") or {}).get("login") or ""),
                    "state": "open",
                    "comments": int((node.get("comments") or {}).get("totalCount") or 0),
                    "created_at": str(node.get("createdAt") or ""),
                    "url": str(node["url"]),
                    "excerpt": text_of(node.get("bodyText")),
                }
            )
        count = search.get("discussionCount")
        return self._mentions(query, "discussion", start, count if isinstance(count, int) else len(rows), rows)

    async def repository_signals(self, repositories: list[str]) -> dict[str, Any]:
        if not repositories or len(repositories) > MAX_REPOSITORIES:
            raise refused("too_many", f"`repositories` is 1 to {MAX_REPOSITORIES} owner/name")
        if not all(isinstance(r, str) and _REPOSITORY.match(r) for r in repositories):
            raise refused("invalid", "each repository is owner/name")
        rows = []
        for name in dict.fromkeys(repositories):
            repo = await self.http.call("GET", f"{GITHUB_URL}/repos/{name}", headers=self._github_headers())
            if not isinstance(repo, dict):
                raise Failure("backend_error", "api.github.com answered something that is not a repository")
            try:
                release = await self.http.call(
                    "GET", f"{GITHUB_URL}/repos/{name}/releases/latest", headers=self._github_headers()
                )
            except Failure as failure:
                if failure.code != "not_found":
                    raise
                release = None
            rows.append(
                {
                    "repository": str(repo.get("full_name") or name),
                    "stars": int(repo.get("stargazers_count") or 0),
                    "forks": int(repo.get("forks_count") or 0),
                    "open_issues": int(repo.get("open_issues_count") or 0),
                    "watchers": int(repo.get("subscribers_count") or 0),
                    "pushed_at": str(repo.get("pushed_at") or ""),
                    "archived": bool(repo.get("archived")),
                    "latest_release": (
                        {
                            "tag": str(release.get("tag_name") or ""),
                            "published_at": str(release.get("published_at") or ""),
                        }
                        if isinstance(release, dict)
                        else None
                    ),
                }
            )
        return {"repositories": rows, "as_of": _iso(self.clock())}
