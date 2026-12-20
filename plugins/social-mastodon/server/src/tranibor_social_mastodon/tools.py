# SPDX-License-Identifier: Apache-2.0
"""The seven operations of `social/social@1`, on Mastodon.

What Mastodon gives, and so what this provider proves:

- **Authors.** The member's account alone (`kind: person`), by its id on the instance. An organisation publishes from
  an account of its own, which a member connects.
- **Idempotence of `publish_post`.** Mastodon takes an `Idempotency-Key` on a new status and answers a replay with the
  first status for an hour; the key sent is a hash of the platform's `action_key`. The server also remembers each
  `action_key` it published while it runs. A replay more than an hour later, after a restart of the server, can
  publish twice: the procedure says so.
- **Length** is the instance's own (`configuration.statuses.max_characters`, 500 on most), each link counted as the
  instance counts it (`characters_reserved_per_url`, 23).
- **A link** is written at the end of the text when the text does not hold it: Mastodon builds the card from the
  page's own metadata, so a `title` is not needed and not sent.
- **Comments** are the replies below the status, oldest first; **figures** are favourites, replies and boosts, and
  Mastodon counts no impression and no click (null).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from .api import STATUS_ID, Mastodon, html_to_text
from .config import Settings
from .errors import Failure, refused

DEFAULT_PAGE = 100
DEFAULT_MAX_CHARACTERS = 500
DEFAULT_URL_CHARACTERS = 23
MAX_REMEMBERED = 2000
#: A status the instance answers with, created this long before the call, is the replay of an earlier one.
REPLAYED = timedelta(seconds=10)
_LINK = re.compile(r"https?://\S+")


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _id(post_id: str) -> str:
    value = (post_id or "").strip()
    if not STATUS_ID.match(value):
        raise refused("invalid", "`post_id` is a Mastodon status id (a number)")
    return value


def _cursor(cursor: str | None) -> int:
    if cursor is None or cursor == "":
        return 0
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode()).decode()
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise refused("bad_cursor", "hand back the previous page's `next_cursor` as it came") from None
    if not decoded.startswith("start:") or not decoded[6:].isdigit():
        raise refused("bad_cursor", "hand back the previous page's `next_cursor` as it came")
    return int(decoded[6:])


def _next_cursor(start: int) -> str:
    return base64.urlsafe_b64encode(f"start:{start}".encode()).decode()


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (when if when.tzinfo else when.replace(tzinfo=UTC)).astimezone(UTC)


def _time(value: Any) -> str | None:
    when = _when(value)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ") if when else None


def idempotency_key(action_key: str) -> str:
    return hashlib.sha256(action_key.encode("utf-8")).hexdigest()


class Social:
    def __init__(self, settings: Settings, api: Mastodon, clock: Callable[[], datetime] | None = None) -> None:
        self.settings = settings
        self.api = api
        self.clock = clock or (lambda: datetime.now(UTC))
        self.limits: tuple[int, int] | None = None
        self.published: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.day = ""
        self.posts_today = 0

    # ─── reads ───

    async def get_provider(self) -> dict[str, Any]:
        provider: dict[str, Any] = {"instance": self.settings.instance, "provider": "Mastodon"}
        if self.settings.entity:
            provider["entity"] = self.settings.entity
        return provider

    async def _me(self, token: str) -> dict[str, Any]:
        me = _mapping(await self.api.request(token, "GET", "/api/v1/accounts/verify_credentials"))
        if not isinstance(me.get("id"), str):
            raise Failure("backend_error", "the Mastodon instance did not say whose token this is")
        return me

    async def list_authors(self, token: str) -> dict[str, Any]:
        me = await self._me(token)
        name = str(me.get("display_name") or "").strip() or str(me.get("acct") or me["id"])
        return {"authors": [{"author_id": me["id"], "kind": "person", "name": name}]}

    async def _status(self, token: str, status_id: str) -> dict[str, Any]:
        return _mapping(await self.api.request(token, "GET", f"/api/v1/statuses/{status_id}"))

    async def _post(self, token: str, status: dict[str, Any], me: str | None = None) -> dict[str, Any]:
        status_id = str(status.get("id") or "")
        author = str(_mapping(status.get("account")).get("id") or "")
        text = html_to_text(str(status.get("content") or ""))
        if me is not None and author == me:
            source = _mapping(await self.api.request(token, "GET", f"/api/v1/statuses/{status_id}/source"))
            if isinstance(source.get("text"), str) and source["text"]:
                text = source["text"]
        post: dict[str, Any] = {
            "post_id": status_id,
            "author_id": author,
            "text": text,
            "url": str(status.get("url") or status.get("uri") or ""),
        }
        card = _mapping(status.get("card"))
        if isinstance(card.get("url"), str):
            post["link_url"] = card["url"]
        published = _time(status.get("created_at"))
        if published:
            post["published_at"] = published
        return post

    async def get_post(self, token: str, post_id: str) -> dict[str, Any]:
        status = await self._status(token, _id(post_id))
        me = await self._me(token)
        return {"post": await self._post(token, status, me["id"])}

    async def list_comments(
        self, token: str, post_id: str, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise refused("invalid", "`limit` is 1 to 100")
        start = _cursor(cursor)
        context = _mapping(await self.api.request(token, "GET", f"/api/v1/statuses/{_id(post_id)}/context"))
        descendants = context.get("descendants")
        every: list[tuple[str, dict[str, Any]]] = []
        for status in descendants if isinstance(descendants, list) else []:
            if not isinstance(status, dict):
                continue
            account = _mapping(status.get("account"))
            comment: dict[str, Any] = {
                "comment_id": str(status.get("id") or ""),
                "text": html_to_text(str(status.get("content") or "")),
            }
            name = str(account.get("display_name") or "").strip() or str(account.get("acct") or "").strip()
            if name:
                comment["author_name"] = name
            created = _time(status.get("created_at"))
            if created:
                comment["created_at"] = created
            every.append((created or "", comment))
        every.sort(key=lambda pair: pair[0])
        page = [comment for _, comment in every[start : start + limit]]
        following = start + len(page)
        return {
            "comments": page,
            "total": len(every),
            "next_cursor": _next_cursor(following) if page and following < len(every) else None,
        }

    async def get_post_stats(self, token: str, post_id: str) -> dict[str, Any]:
        status_id = _id(post_id)
        status = await self._status(token, status_id)

        def figure(name: str) -> int | None:
            value = status.get(name)
            return value if isinstance(value, int) else None

        return {
            "stats": {
                "post_id": status_id,
                "as_of": self.clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "impressions": None,
                "clicks": None,
                "reactions": figure("favourites_count"),
                "comments": figure("replies_count"),
                "reposts": figure("reblogs_count"),
            }
        }

    # ─── writes ───

    async def _limits(self, token: str) -> tuple[int, int]:
        if self.limits is None:
            instance = _mapping(await self.api.request(token, "GET", "/api/v2/instance"))
            statuses = _mapping(_mapping(instance.get("configuration")).get("statuses"))
            most, per_url = statuses.get("max_characters"), statuses.get("characters_reserved_per_url")
            self.limits = (
                most if isinstance(most, int) and most > 0 else DEFAULT_MAX_CHARACTERS,
                per_url if isinstance(per_url, int) and per_url > 0 else DEFAULT_URL_CHARACTERS,
            )
        return self.limits

    @staticmethod
    def length(text: str, per_url: int) -> int:
        """The length as Mastodon counts it: characters, each link as `per_url`."""
        return len(_LINK.sub("x" * per_url, text))

    def _count_a_post(self) -> None:
        today = self.clock().strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.posts_today = today, 0
        if self.posts_today >= self.settings.daily_post_limit:
            raise Failure(
                "rate_limited",
                f"this server published {self.posts_today} posts today, its ceiling (`daily_post_limit`): "
                "nothing was sent; tomorrow, or a higher ceiling",
            )
        self.posts_today += 1

    async def publish_post(
        self, token: str, action_key: str, author_id: str, text: str, link: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        if action_key in self.published:
            post = self.published[action_key]
            return {"post_id": post["post_id"], "created": False, "post": post}
        if not text or not text.strip():
            raise refused("invalid", "`text` is required")
        status_text = text
        if link is not None:
            url = str(link.get("url") or "")
            if not url.startswith("https://") or len(url) > 2000 or any(c.isspace() for c in url):
                raise refused("invalid", "`link.url` is an https address")
            if url not in text:
                status_text = f"{text.rstrip()}\n\n{url}"
        most, per_url = await self._limits(token)
        length = self.length(status_text, per_url)
        if length > most:
            raise refused("too_long", f"this instance takes at most {most} characters; this text has {length}")
        me = await self._me(token)
        if (author_id or "").strip() != me["id"]:
            raise refused("not_an_author", "the member may publish only as their own account (see `list_authors`)")
        self._count_a_post()
        started = self.clock()
        status = _mapping(
            await self.api.request(
                token,
                "POST",
                "/api/v1/statuses",
                body={"status": status_text, "visibility": "public"},
                headers={"Idempotency-Key": idempotency_key(action_key)},
            )
        )
        if not isinstance(status.get("id"), str):
            raise Failure("backend_error", "the instance published but did not say the status's id: check the account")
        created_at = _when(status.get("created_at"))
        replayed = created_at is not None and created_at < started - REPLAYED
        if replayed:
            self.posts_today -= 1  # the instance published nothing
        post = await self._post(token, status)
        post["text"] = status_text if not replayed else post["text"]
        self.published[action_key] = post
        while len(self.published) > MAX_REMEMBERED:
            self.published.popitem(last=False)
        return {"post_id": post["post_id"], "created": not replayed, "post": post}

    async def delete_post(self, token: str, action_key: str, post_id: str, reason: str | None = None) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        if reason is not None and len(reason) > 500:
            raise refused("invalid", "`reason` is at most 500 characters")
        status_id = _id(post_id)
        try:
            status = await self._status(token, status_id)
        except Failure as failure:
            if failure.code == "not_found":
                return {"post_id": status_id, "deleted": False}
            raise
        me = await self._me(token)
        if str(_mapping(status.get("account")).get("id") or "") != me["id"]:
            raise refused("not_an_author", "the status's author is not the member's account")
        try:
            await self.api.request(token, "DELETE", f"/api/v1/statuses/{status_id}")
        except Failure as failure:
            if failure.code == "not_found":
                return {"post_id": status_id, "deleted": False}
            raise
        return {"post_id": status_id, "deleted": True}
