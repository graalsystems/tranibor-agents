# SPDX-License-Identifier: Apache-2.0
"""The seven operations of `articles/articles@1`, on dev.to.

What dev.to gives, and so what this provider proves:

- **The account's articles** come from `GET /articles/me/all` (drafts and published alike, with their figures), read
  whole (up to 10,000) and ordered by id, most recent first: dev.to's `GET /articles/{id}` does not serve a draft.
- **No deletion.** dev.to's API cannot delete an article. So `create_draft` has no compensation (a draft is seen by
  nobody but the account; a person deletes it on dev.to), and undoing a publication is `unpublish_article`, which
  makes the article a draft again (`published: false`).
- **Idempotence of `create_draft`.** dev.to takes no idempotency key. The server remembers each `action_key` while it
  runs, and before writing it looks for an article of the account at the same `canonical_url` (else a draft with the
  same title): a replay after a restart writes nothing.
- **A daily ceiling** of drafts and publications in this process (`daily_write_limit`).
"""

from __future__ import annotations

import base64
import binascii
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .config import Settings
from .errors import Failure, refused
from .forem import Forem

MAX_TITLE = 128
MAX_TAGS = 4
MAX_BODY = 200_000
PER_PAGE = 1000
MAX_PAGES = 10
MAX_REMEMBERED = 2000
DEFAULT_PAGE = 100


def _cursor(cursor: str | None) -> int:
    if cursor is None or cursor == "":
        return 0
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode()).decode()
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise refused("bad_cursor", "hand back the previous page's `next_cursor` as it came") from None
    if not decoded.startswith("offset:") or not decoded[7:].isdigit():
        raise refused("bad_cursor", "hand back the previous page's `next_cursor` as it came")
    return int(decoded[7:])


def _next_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"offset:{offset}".encode()).decode()


def _iso(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tags(raw: dict[str, Any]) -> list[str]:
    tags: Any = raw.get("tag_list")
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    if not isinstance(tags, list):
        tags = raw.get("tags")
    if not isinstance(tags, list):
        return []
    return [str(t) for t in tags if str(t).strip()]


def article_of(raw: dict[str, Any], body: bool = False) -> dict[str, Any]:
    article: dict[str, Any] = {
        "article_id": str(raw.get("id") or ""),
        "title": str(raw.get("title") or ""),
        "status": "published" if raw.get("published") else "draft",
        "url": str(raw.get("url") or ""),
        "tags": _tags(raw),
    }
    for key, source in (("canonical_url", "canonical_url"), ("cover_image_url", "cover_image")):
        if isinstance(raw.get(source), str) and raw[source]:
            article[key] = raw[source]
    published = _iso(raw.get("published_at")) if raw.get("published") else None
    if published:
        article["published_at"] = published
    if body:
        article["body_markdown"] = str(raw.get("body_markdown") or "")
    return article


def _check_id(article_id: str) -> int:
    value = (article_id or "").strip()
    if not value.isdigit() or len(value) > 18:
        raise refused("invalid", "`article_id` is a dev.to article id, a number")
    return int(value)


def _check_https(value: str | None, what: str) -> None:
    if value is not None and (not value.startswith("https://") or len(value) > 2000 or not value.isprintable()):
        raise refused("invalid", f"`{what}` is an https address")


class Articles:
    def __init__(self, settings: Settings, forem: Forem, clock: Callable[[], datetime] | None = None) -> None:
        self.settings = settings
        self.forem = forem
        self.clock = clock or (lambda: datetime.now(UTC))
        #: action_key -> the article it wrote (this process only).
        self.written: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.day = ""
        self.writes_today = 0

    # ─── reads ───

    async def get_provider(self) -> dict[str, Any]:
        provider: dict[str, Any] = {"instance": self.settings.instance, "provider": "dev.to"}
        try:
            me = await self.forem.call("GET", "/users/me")
        except Failure:
            me = None
        if isinstance(me, dict) and me.get("username"):
            provider["account"] = str(me["username"])
        if self.settings.entity:
            provider["entity"] = self.settings.entity
        return provider

    async def _all(self) -> list[dict[str, Any]]:
        """Every article of the account, most recent first."""
        found: list[dict[str, Any]] = []
        for page in range(1, MAX_PAGES + 1):
            rows = await self.forem.call(
                "GET", "/articles/me/all", query={"page": str(page), "per_page": str(PER_PAGE)}
            )
            if not isinstance(rows, list):
                raise Failure("backend_error", "dev.to answered something that is not a list of articles")
            found.extend(r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), int))
            if len(rows) < PER_PAGE:
                break
        return sorted(found, key=lambda r: int(r["id"]), reverse=True)

    async def _one(self, article_id: str) -> dict[str, Any]:
        wanted = _check_id(article_id)
        for raw in await self._all():
            if raw["id"] == wanted:
                return raw
        raise Failure("not_found", "the account has no such article on dev.to")

    async def list_articles(
        self, status: str | None = None, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> dict[str, Any]:
        if status not in (None, "draft", "published"):
            raise refused("invalid", "`status` is `draft` or `published`")
        if not 1 <= limit <= 100:
            raise refused("invalid", "`limit` is 1 to 100")
        offset = _cursor(cursor)
        every = [article_of(r) for r in await self._all()]
        if status:
            every = [a for a in every if a["status"] == status]
        page = every[offset : offset + limit]
        following = offset + len(page)
        return {
            "articles": page,
            "total": len(every),
            "next_cursor": _next_cursor(following) if page and following < len(every) else None,
        }

    async def get_article(self, article_id: str) -> dict[str, Any]:
        return {"article": article_of(await self._one(article_id), body=True)}

    async def get_article_stats(self, article_id: str) -> dict[str, Any]:
        raw = await self._one(article_id)

        def figure(*names: str) -> int | None:
            for name in names:
                if isinstance(raw.get(name), int):
                    return int(raw[name])
            return None

        return {
            "stats": {
                "article_id": str(raw["id"]),
                "as_of": self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
                "views": figure("page_views_count"),
                "reactions": figure("public_reactions_count", "positive_reactions_count"),
                "comments": figure("comments_count"),
            }
        }

    # ─── writes ───

    def _count_a_write(self) -> None:
        today = self.clock().strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.writes_today = today, 0
        if self.writes_today >= self.settings.daily_write_limit:
            raise Failure(
                "rate_limited",
                f"this server wrote {self.writes_today} drafts and publications today, its ceiling "
                "(`daily_write_limit`): nothing was sent; tomorrow, or a higher ceiling",
            )
        self.writes_today += 1

    def _remember(self, action_key: str, article: dict[str, Any]) -> None:
        self.written[action_key] = article
        while len(self.written) > MAX_REMEMBERED:
            self.written.popitem(last=False)

    @staticmethod
    def _key(action_key: str) -> None:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")

    async def create_draft(
        self,
        action_key: str,
        title: str,
        body_markdown: str,
        tags: list[str] | None = None,
        canonical_url: str | None = None,
        cover_image_url: str | None = None,
    ) -> dict[str, Any]:
        self._key(action_key)
        if action_key in self.written:
            article = self.written[action_key]
            return {"article_id": article["article_id"], "created": False, "article": article}
        title = (title or "").strip()
        if not title or not (body_markdown or "").strip():
            raise refused("invalid", "`title` and `body_markdown` are required")
        if len(title) > MAX_TITLE:
            raise refused(
                "too_long", f"dev.to takes a title of at most {MAX_TITLE} characters; this one has {len(title)}"
            )
        if len(body_markdown) > MAX_BODY:
            raise refused("too_long", f"the body is at most {MAX_BODY} characters")
        tags = list(dict.fromkeys(tags or []))
        if len(tags) > MAX_TAGS:
            raise refused("too_many_tags", f"dev.to takes at most {MAX_TAGS} tags; {len(tags)} were given")
        if not all(t.isascii() and t.isalnum() and t == t.lower() and len(t) <= 30 for t in tags):
            raise refused("invalid", "a tag is lower-case letters and digits, at most 30")
        _check_https(canonical_url, "canonical_url")
        _check_https(cover_image_url, "cover_image_url")
        for raw in await self._all():
            same_place = canonical_url is not None and raw.get("canonical_url") == canonical_url
            same_draft = canonical_url is None and not raw.get("published") and raw.get("title") == title
            if same_place or same_draft:
                article = article_of(raw)
                self._remember(action_key, article)
                return {"article_id": article["article_id"], "created": False, "article": article}
        self._count_a_write()
        body: dict[str, Any] = {"title": title, "body_markdown": body_markdown, "published": False, "tags": tags}
        if canonical_url:
            body["canonical_url"] = canonical_url
        if cover_image_url:
            body["main_image"] = cover_image_url
        raw = await self.forem.call("POST", "/articles", body={"article": body})
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), int):
            raise Failure("backend_error", "dev.to wrote the draft but did not say its id: check the account")
        article = article_of({**raw, "published": False})
        self._remember(action_key, article)
        return {"article_id": article["article_id"], "created": True, "article": article}

    async def publish_article(self, action_key: str, article_id: str) -> dict[str, Any]:
        self._key(action_key)
        current = await self._one(article_id)
        if current.get("published"):
            return {"article_id": str(current["id"]), "changed": False, "article": article_of(current)}
        self._count_a_write()
        raw = await self.forem.call("PUT", f"/articles/{current['id']}", body={"article": {"published": True}})
        merged = {**current, **(raw if isinstance(raw, dict) else {}), "published": True}
        return {"article_id": str(current["id"]), "changed": True, "article": article_of(merged)}

    async def unpublish_article(self, action_key: str, article_id: str, reason: str | None = None) -> dict[str, Any]:
        self._key(action_key)
        if reason is not None and len(reason) > 500:
            raise refused("invalid", "`reason` is at most 500 characters")
        current = await self._one(article_id)
        if not current.get("published"):
            return {"article_id": str(current["id"]), "changed": False}
        await self.forem.call("PUT", f"/articles/{current['id']}", body={"article": {"published": False}})
        return {"article_id": str(current["id"]), "changed": True}
