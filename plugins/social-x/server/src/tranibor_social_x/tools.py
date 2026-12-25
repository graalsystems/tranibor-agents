# SPDX-License-Identifier: Apache-2.0
"""The seven operations of `social/social@1`, on X.

What X gives, and so what this provider proves:

- **Authors.** The person's account alone (`kind: person`), by its id. An organisation publishes from an account of its
  own, which the person who looks after it connects.
- **Idempotence of `publish_post`**, in this order: the server remembers each `action_key` it published while it runs;
  before each publication it reads the account's posts of the last 24 hours and finds one with the same text (a read
  that fails stops the publication: nothing is sent blind); it sends X's `Idempotency-Key`, a hash of the
  `action_key`, which X honours for 24 hours only "when enabled for the calling app". When X's answer is lost, the
  server reads the account again at once; when the post is not there yet, a replay of the action sends nothing for
  two minutes, the time for the post to show, and looks again.
- **Length** is X's weighted length (`weighted.py`), refused here before X is called.
- **A link** is written at the end of the text when the text does not hold it: X builds the card from the page's own
  metadata, so `title` and `description` are not sent.
- **Comments** are the direct replies, from X's recent search, which reaches seven days back: an older post is
  `not_supported`. **Figures** are X's public metrics, and the link clicks of the person's own post for 30 days.
- **A daily ceiling** of publications in this process (`daily_post_limit`).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import re
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from .api import X
from .config import Settings
from .errors import Failure, refused
from .weighted import holds, invalid, length, readable, same

DEFAULT_PAGE = 100
#: The longest text the profile hands over, in characters.
MAX_TEXT = 3000
MAX_REMEMBERED = 2000
REPLAY_WINDOW = timedelta(hours=24)
#: How long a replay sends nothing after an attempt X did not answer.
SETTLING = timedelta(minutes=2)
#: How far back X's recent search and its non-public figures reach.
SEARCHED = timedelta(days=7)
CLICKS_COUNTED = timedelta(days=30)
#: Pages of 100 read from X in one call, at most.
MAX_PAGES = 5
POST_FIELDS = "author_id,created_at,entities,note_tweet"
_ID = re.compile(r"^[0-9]{1,19}$")


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _rows(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _id(post_id: str) -> str:
    value = (post_id or "").strip()
    if not _ID.match(value):
        raise refused("invalid", "`post_id` is an X post's id (a number)")
    return value


def post_url(post_id: str) -> str:
    return f"https://x.com/i/web/status/{post_id}"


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


def _rfc3339(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def idempotency_key(action_key: str) -> str:
    return hashlib.sha256(action_key.encode("utf-8")).hexdigest()


class Social:
    def __init__(self, settings: Settings, api: X, clock: Callable[[], datetime] | None = None) -> None:
        self.settings = settings
        self.api = api
        self.clock = clock or (lambda: datetime.now(UTC))
        #: One publication at a time, so two calls with the same `action_key` cannot both find nothing and publish.
        self.publishing = asyncio.Lock()
        #: action_key -> the post it published (this process only).
        self.published: OrderedDict[str, dict[str, Any]] = OrderedDict()
        #: action_key -> when X left it without an answer (this process only).
        self.unanswered: OrderedDict[str, datetime] = OrderedDict()
        self.day = ""
        self.posts_today = 0

    # ─── reads ───

    async def get_provider(self) -> dict[str, Any]:
        provider: dict[str, Any] = {"instance": self.settings.instance, "provider": "X"}
        if self.settings.entity:
            provider["entity"] = self.settings.entity
        return provider

    async def _me(self, token: str) -> dict[str, Any]:
        return await self.api.one(token, "/2/users/me")

    async def list_authors(self, token: str) -> dict[str, Any]:
        me = await self._me(token)
        name = str(me.get("name") or "").strip() or str(me.get("username") or me["id"])
        return {"authors": [{"author_id": str(me["id"]), "kind": "person", "name": name}]}

    async def _raw_post(self, token: str, post_id: str, fields: str = POST_FIELDS) -> dict[str, Any]:
        return await self.api.one(token, f"/2/tweets/{post_id}", {"tweet.fields": fields})

    @staticmethod
    def _post(raw: dict[str, Any]) -> dict[str, Any]:
        post_id = str(raw["id"])
        text, link = readable(raw)
        post: dict[str, Any] = {
            "post_id": post_id,
            "author_id": str(raw.get("author_id") or ""),
            "text": text,
            "url": post_url(post_id),
        }
        if link:
            post["link_url"] = link
        published = _when(raw.get("created_at"))
        if published:
            post["published_at"] = _rfc3339(published)
        return post

    async def get_post(self, token: str, post_id: str) -> dict[str, Any]:
        return {"post": self._post(await self._raw_post(token, _id(post_id)))}

    async def list_comments(
        self, token: str, post_id: str, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise refused("invalid", "`limit` is 1 to 100")
        start = _cursor(cursor)
        identifier = _id(post_id)
        published = _when((await self._raw_post(token, identifier, "created_at")).get("created_at"))
        if published is None or published < self.clock() - SEARCHED:
            raise Failure(
                "not_supported",
                "X's search reaches seven days back: the replies of an older post are read on X, not here",
            )
        every = await self._replies(token, identifier)
        page = every[start : start + limit]
        following = start + len(page)
        return {
            "comments": page,
            "total": len(every),
            "next_cursor": _next_cursor(following) if page and following < len(every) else None,
        }

    async def _replies(self, token: str, post_id: str) -> list[dict[str, Any]]:
        """Every direct reply, oldest first. X gives the newest first, so all of them are read."""
        query = {
            "query": f"in_reply_to_tweet_id:{post_id}",
            "max_results": "100",
            "tweet.fields": POST_FIELDS,
            "expansions": "author_id",
            "user.fields": "name",
        }
        found: list[tuple[str, int, dict[str, Any]]] = []
        for _ in range(MAX_PAGES):
            answer = await self.api.request(token, "GET", "/2/tweets/search/recent", query=query)
            names = {
                str(user.get("id")): str(user.get("name") or "").strip()
                for user in _rows(_mapping(answer.get("includes")).get("users"))
            }
            for raw in _rows(answer.get("data")):
                comment: dict[str, Any] = {"comment_id": str(raw.get("id") or ""), "text": readable(raw)[0]}
                name = names.get(str(raw.get("author_id")))
                if name:
                    comment["author_name"] = name
                created = _when(raw.get("created_at"))
                if created:
                    comment["created_at"] = _rfc3339(created)
                number = int(comment["comment_id"]) if _ID.match(comment["comment_id"]) else 0
                found.append((comment.get("created_at", ""), number, comment))
            following = _mapping(answer.get("meta")).get("next_token")
            if not following:
                return [comment for _, _, comment in sorted(found, key=lambda reply: reply[:2])]
            query["next_token"] = str(following)
        raise Failure(
            "not_supported", f"this post has more than {MAX_PAGES * 100} replies: they are read on X, not here"
        )

    async def get_post_stats(self, token: str, post_id: str) -> dict[str, Any]:
        identifier = _id(post_id)
        raw = await self._raw_post(token, identifier, "author_id,created_at,public_metrics")
        counted = _mapping(raw.get("public_metrics"))
        clicks = await self._clicks(token, identifier, raw)

        def figure(name: str) -> int | None:
            value = counted.get(name)
            return value if isinstance(value, int) else None

        return {
            "stats": {
                "post_id": identifier,
                "as_of": _rfc3339(self.clock()),
                "impressions": figure("impression_count"),
                "clicks": clicks,
                "reactions": figure("like_count"),
                "comments": figure("reply_count"),
                "reposts": figure("retweet_count"),
            }
        }

    async def _clicks(self, token: str, post_id: str, raw: dict[str, Any]) -> int | None:
        """X counts a link's clicks for the post's own author, for 30 days; null otherwise."""
        published = _when(raw.get("created_at"))
        if published is None or published < self.clock() - CLICKS_COUNTED:
            return None
        if raw.get("author_id") != (await self._me(token))["id"]:
            return None
        try:
            own = await self._raw_post(token, post_id, "non_public_metrics")
        except Failure as failure:
            if failure.code in ("rate_limited", "identity_unavailable"):
                raise
            return None
        value = _mapping(own.get("non_public_metrics")).get("url_link_clicks")
        return value if isinstance(value, int) else None

    # ─── writes ───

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

    async def _same_post(self, token: str, author: str, text: str) -> dict[str, Any] | None:
        """A post of `author` with this text in the last 24 hours. A read that fails is raised: without it, whether
        the post is already public is not known."""
        since = self.clock() - REPLAY_WINDOW
        query = {
            "max_results": "100",
            "start_time": _rfc3339(since),
            "exclude": "retweets,replies",
            "tweet.fields": POST_FIELDS,
        }
        while True:
            answer = await self.api.request(token, "GET", f"/2/users/{author}/tweets", query=query)
            for raw in _rows(answer.get("data")):
                if raw.get("id") and same(readable(raw)[0], text):
                    return self._post({**raw, "author_id": author})
            following = _mapping(answer.get("meta")).get("next_token")
            if not following or following == query.get("pagination_token"):
                return None
            query["pagination_token"] = str(following)

    def _text(self, text: str, link: dict[str, Any] | None) -> str:
        """The text X receives: `text`, and the link at its end when the text does not hold it."""
        if not text or not text.strip():
            raise refused("invalid", "`text` is required")
        if len(text) > MAX_TEXT:
            raise refused("too_long", f"the profile takes at most {MAX_TEXT} characters; this text has {len(text)}")
        whole = text
        if link is not None:
            url = str(link.get("url") or "")
            if not url.startswith("https://") or len(url) > 2000 or any(c.isspace() for c in url):
                raise refused("invalid", "`link.url` is an https address")
            if not holds(text, url):
                whole = f"{text.rstrip()}\n\n{url}"
        if invalid(whole):
            raise refused(
                "invalid",
                "`text` holds a character X refuses (U+FFFE, U+FEFF, U+FFFF), or a dotted name of more than 15 parts",
            )
        weighted, most = length(whole), self.settings.max_length
        if weighted > most:
            raise refused(
                "too_long",
                f"X takes at most {most} characters here; this text counts {weighted} (a link counts 23, an emoji or "
                "a CJK character 2)",
            )
        return whole

    async def publish_post(
        self, token: str, action_key: str, author_id: str, text: str, link: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        async with self.publishing:
            if action_key in self.published:
                post = self.published[action_key]
                return {"post_id": post["post_id"], "created": False, "post": post}
            whole = self._text(text, link)
            author = str((await self._me(token))["id"])
            if (author_id or "").strip() != author:
                raise refused("not_an_author", "the person may publish only as their own account (see `list_authors`)")
            existing = await self._same_post(token, author, whole)
            if existing is not None:
                return self._done(action_key, existing, created=False)
            asked = self.unanswered.get(action_key)
            if asked is not None and self.clock() < asked + SETTLING:
                raise Failure(
                    "conflict",
                    "X did not answer the first attempt of this action, and the post does not show yet: nothing was "
                    f"sent again; replay it in {int(SETTLING.total_seconds() // 60)} minutes",
                )
            self._count_a_post()
            try:
                post = await self._create(token, action_key, author, whole)
            except Failure as failure:
                return await self._after_a_failure(token, action_key, author, whole, failure)
            if link is not None:
                post["link_url"] = str(link["url"])
            return self._done(action_key, post, created=True)

    async def _create(self, token: str, action_key: str, author: str, whole: str) -> dict[str, Any]:
        answer = await self.api.request(
            token,
            "POST",
            "/2/tweets",
            body={"text": whole},
            headers={"Idempotency-Key": idempotency_key(action_key)},
        )
        post_id = str(_mapping(answer.get("data")).get("id") or "")
        if not _ID.match(post_id):
            raise Failure("backend_error", "X answered without the post's id")
        return {
            "post_id": post_id,
            "author_id": author,
            "text": whole,
            "url": post_url(post_id),
            "published_at": _rfc3339(self.clock()),
        }

    async def _after_a_failure(
        self, token: str, action_key: str, author: str, whole: str, failure: Failure
    ) -> dict[str, Any]:
        """X did not say it published. A lost answer may hide a post that is public, and so may a refusal of the text
        as a duplicate: the account says which. Any other refusal published nothing."""
        lost = failure.code in ("backend_error", "conflict")
        if not lost and not str(failure).startswith("refused: forbidden"):
            raise failure
        if lost:
            self.unanswered[action_key] = self.clock()
            while len(self.unanswered) > MAX_REMEMBERED:
                self.unanswered.popitem(last=False)
        try:
            found = await self._same_post(token, author, whole)
        except Failure:
            found = None
        if found is not None:
            return self._done(action_key, found, created=lost)
        if lost:
            raise Failure(
                failure.code,
                f"{failure.args[0]}: whether the post is public is not known, and it does not show on the account yet; "
                "a replay of this action looks for it before sending anything",
                failure.status,
            )
        raise failure

    def _done(self, action_key: str, post: dict[str, Any], *, created: bool) -> dict[str, Any]:
        self.unanswered.pop(action_key, None)
        self.published[action_key] = post
        while len(self.published) > MAX_REMEMBERED:
            self.published.popitem(last=False)
        return {"post_id": post["post_id"], "created": created, "post": post}

    async def delete_post(self, token: str, action_key: str, post_id: str, reason: str | None = None) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        if reason is not None and len(reason) > 500:
            raise refused("invalid", "`reason` is at most 500 characters")
        identifier = _id(post_id)
        try:
            author = (await self._raw_post(token, identifier, "author_id")).get("author_id")
        except Failure as failure:
            if failure.code == "not_found":
                return {"post_id": identifier, "deleted": False}
            raise
        if author != (await self._me(token))["id"]:
            raise refused("not_an_author", "the post's author is not the person's account")
        try:
            answer = await self.api.request(token, "DELETE", f"/2/tweets/{identifier}")
        except Failure as failure:
            if failure.code == "not_found":
                return {"post_id": identifier, "deleted": False}
            raise
        if _mapping(answer.get("data")).get("deleted") is not True:
            raise Failure("backend_error", "X did not say the post is deleted: look at the account")
        return {"post_id": identifier, "deleted": True}
