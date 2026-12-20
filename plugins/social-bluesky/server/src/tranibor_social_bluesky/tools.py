# SPDX-License-Identifier: Apache-2.0
"""The seven operations of `social/social@1`, on Bluesky.

What Bluesky gives, and so what this provider proves:

- **Authors.** The member alone (`kind: person`), by their DID. An organisation publishes on Bluesky with an account
  of its own: a member connects that account's handle and app password, and it is then their author.
- **Idempotence of `publish_post`** is Bluesky's own: the record key is derived from the `action_key`
  (`record_key.py`), and an account holds one record per key. A replay finds the post and publishes nothing, on any
  process and after any restart (`created: false`).
- **Comments** are the direct replies of the post's thread, oldest first, each with its author's display name (or
  handle). **Figures** are Bluesky's likes, reposts and replies; it counts no impression and no click (null).
- **A daily ceiling** of publications in this process (`daily_post_limit`), so a looping workflow cannot flood the
  account.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .config import Settings
from .errors import Failure, refused
from .record_key import record_key
from .richtext import MAX_GRAPHEMES, facets, graphemes
from .xrpc import Member, Xrpc

POST = "app.bsky.feed.post"
DEFAULT_PAGE = 100
_URI = re.compile(r"^at://(did:[a-z]+:[A-Za-z0-9._:%-]{1,2000})/app\.bsky\.feed\.post/([A-Za-z0-9._:~-]{1,512})$")


def _parse(post_id: str) -> tuple[str, str]:
    match = _URI.match((post_id or "").strip())
    if not match or match.group(2) in (".", ".."):
        raise refused("invalid", "`post_id` is a Bluesky post's at:// address (at://did:…/app.bsky.feed.post/…)")
    return match.group(1), match.group(2)


def post_url(did: str, rkey: str) -> str:
    return f"https://bsky.app/profile/{did}/post/{rkey}"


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


def _time(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


class Social:
    def __init__(self, settings: Settings, xrpc: Xrpc, clock: Callable[[], datetime] | None = None) -> None:
        self.settings = settings
        self.xrpc = xrpc
        self.clock = clock or (lambda: datetime.now(UTC))
        self.day = ""
        self.posts_today = 0

    def _now(self) -> str:
        return self.clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    # ─── reads ───

    async def get_provider(self) -> dict[str, Any]:
        provider: dict[str, Any] = {"instance": self.settings.instance, "provider": "Bluesky"}
        if self.settings.entity:
            provider["entity"] = self.settings.entity
        return provider

    async def list_authors(self, member: Member) -> dict[str, Any]:
        session = await self.xrpc.session(member)
        profile = await self.xrpc.call(member, "GET", "app.bsky.actor.getProfile", params={"actor": session.did})
        name = str(profile.get("displayName") or "").strip() or session.handle
        return {"authors": [{"author_id": session.did, "kind": "person", "name": name}]}

    async def _record(self, member: Member, did: str, rkey: str) -> dict[str, Any]:
        return await self.xrpc.call(
            member, "GET", "com.atproto.repo.getRecord", params={"repo": did, "collection": POST, "rkey": rkey}
        )

    @staticmethod
    def _post(did: str, rkey: str, value: dict[str, Any]) -> dict[str, Any]:
        post: dict[str, Any] = {
            "post_id": f"at://{did}/{POST}/{rkey}",
            "author_id": did,
            "text": str(value.get("text") or ""),
            "url": post_url(did, rkey),
        }
        embed = value.get("embed")
        external = embed.get("external") if isinstance(embed, dict) else None
        if isinstance(external, dict) and isinstance(external.get("uri"), str):
            post["link_url"] = external["uri"]
        published = _time(value.get("createdAt"))
        if published:
            post["published_at"] = published
        return post

    async def get_post(self, member: Member, post_id: str) -> dict[str, Any]:
        did, rkey = _parse(post_id)
        record = await self._record(member, did, rkey)
        value = record.get("value")
        return {"post": self._post(did, rkey, value if isinstance(value, dict) else {})}

    async def list_comments(
        self, member: Member, post_id: str, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise refused("invalid", "`limit` is 1 to 100")
        start = _cursor(cursor)
        did, rkey = _parse(post_id)
        thread = await self.xrpc.call(
            member,
            "GET",
            "app.bsky.feed.getPostThread",
            params={"uri": f"at://{did}/{POST}/{rkey}", "depth": 1, "parentHeight": 0},
        )
        root = thread.get("thread")
        replies = root.get("replies") if isinstance(root, dict) else None
        every: list[tuple[str, dict[str, Any]]] = []
        for reply in replies if isinstance(replies, list) else []:
            view = reply.get("post") if isinstance(reply, dict) else None
            if not isinstance(view, dict):
                continue  # a blocked or deleted reply
            record = _mapping(view.get("record"))
            author = _mapping(view.get("author"))
            comment: dict[str, Any] = {"comment_id": str(view.get("uri") or ""), "text": str(record.get("text") or "")}
            name = str(author.get("displayName") or "").strip() or str(author.get("handle") or "").strip()
            if name:
                comment["author_name"] = name
            created = _time(record.get("createdAt"))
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

    async def get_post_stats(self, member: Member, post_id: str) -> dict[str, Any]:
        did, rkey = _parse(post_id)
        uri = f"at://{did}/{POST}/{rkey}"
        found = await self.xrpc.call(member, "GET", "app.bsky.feed.getPosts", params={"uris": uri})
        posts = found.get("posts")
        view = posts[0] if isinstance(posts, list) and posts and isinstance(posts[0], dict) else None
        if view is None:
            raise Failure("not_found", "Bluesky has no such post")

        def figure(name: str) -> int | None:
            value = view.get(name)
            return value if isinstance(value, int) else None

        return {
            "stats": {
                "post_id": uri,
                "as_of": self.clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "impressions": None,
                "clicks": None,
                "reactions": figure("likeCount"),
                "comments": figure("replyCount"),
                "reposts": figure("repostCount"),
            }
        }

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

    async def _existing(self, member: Member, did: str, rkey: str, text: str) -> dict[str, Any] | None:
        """The post this action already published, or None. Another text under the same key is a conflict."""
        try:
            record = await self._record(member, did, rkey)
        except Failure as failure:
            if failure.code == "not_found":
                return None
            raise
        value = _mapping(record.get("value"))
        if value.get("text") != text:
            raise Failure("conflict", "this action already published a different post: a new action is needed")
        return self._post(did, rkey, value)

    async def publish_post(
        self, member: Member, action_key: str, author_id: str, text: str, link: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        if not text or not text.strip():
            raise refused("invalid", "`text` is required")
        count = graphemes(text)
        if count > MAX_GRAPHEMES:
            raise refused("too_long", f"Bluesky takes at most {MAX_GRAPHEMES} characters; this text has {count}")
        embed: dict[str, Any] | None = None
        if link is not None:
            url = str(link.get("url") or "")
            if not url.startswith("https://") or len(url) > 2000:
                raise refused("invalid", "`link.url` is an https address")
            title = str(link.get("title") or "").strip()
            if not title:
                raise refused("title_required", "Bluesky shows a link as a card with a title: give `link.title`")
            embed = {
                "$type": "app.bsky.embed.external",
                "external": {"uri": url, "title": title[:200], "description": str(link.get("description") or "")[:300]},
            }
        session = await self.xrpc.session(member)
        if (author_id or "").strip() != session.did:
            raise refused("not_an_author", "the member may publish only as their own account (see `list_authors`)")
        rkey = record_key(action_key)
        existing = await self._existing(member, session.did, rkey, text)
        if existing is not None:
            return {"post_id": existing["post_id"], "created": False, "post": existing}
        self._count_a_post()
        record: dict[str, Any] = {"$type": POST, "text": text, "createdAt": self._now()}
        found = facets(text)
        if found:
            record["facets"] = found
        if embed is not None:
            record["embed"] = embed
        try:
            await self.xrpc.call(
                member,
                "POST",
                "com.atproto.repo.createRecord",
                body={"repo": session.did, "collection": POST, "rkey": rkey, "record": record, "validate": True},
            )
        except Failure as failure:
            # Two replays at once: the other one published it under the same key.
            raced = await self._existing(member, session.did, rkey, text) if failure.code == "refused" else None
            if raced is None:
                raise
            return {"post_id": raced["post_id"], "created": False, "post": raced}
        post = self._post(session.did, rkey, record)
        return {"post_id": post["post_id"], "created": True, "post": post}

    async def delete_post(
        self, member: Member, action_key: str, post_id: str, reason: str | None = None
    ) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        if reason is not None and len(reason) > 500:
            raise refused("invalid", "`reason` is at most 500 characters")
        did, rkey = _parse(post_id)
        uri = f"at://{did}/{POST}/{rkey}"
        session = await self.xrpc.session(member)
        if did != session.did:
            raise refused("not_an_author", "the post's author is not the member's account")
        try:
            await self._record(member, did, rkey)
        except Failure as failure:
            if failure.code == "not_found":
                return {"post_id": uri, "deleted": False}
            raise
        await self.xrpc.call(
            member, "POST", "com.atproto.repo.deleteRecord", body={"repo": did, "collection": POST, "rkey": rkey}
        )
        return {"post_id": uri, "deleted": True}
