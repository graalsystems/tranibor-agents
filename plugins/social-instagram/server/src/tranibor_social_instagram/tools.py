# SPDX-License-Identifier: Apache-2.0
"""The seven operations of `social/social@1` on Instagram, and `publish_media_post`, this provider's own.

What Instagram gives, and so what this provider proves:

- **Authors.** The professional account the member's token was generated for, alone (`kind: organization`).
- **A post is an image or a video.** There is no post of a text, so `publish_post` is `not_supported`, always; a link in
  a caption is not one people can press, so none is taken.
- **Three steps.** Each file waits at a signed address (`storage.py`); a container is made from it and read until
  Instagram says `FINISHED`; then it is published. Nothing is public before the last step, and a failure before it
  publishes nothing.
- **Idempotence.** The server remembers each `action_key` it published, and the container of one it started: a replay
  asks Instagram what became of that container, which says `PUBLISHED` even when the first answer was lost. A replay
  after a restart of the server can publish twice: the procedure says so.
- **Deletion.** This API deletes nothing: `delete_post` is `not_supported`, and a person deletes in the application.
- **Figures**: `views` as impressions, likes as reactions, comments; Instagram gives no click and no repost (null).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .config import Settings
from .errors import Failure, refused
from .instagram import NUMERIC_ID, Instagram
from .media import Media, read_media
from .storage import Storage

DEFAULT_PAGE = 100
MAX_TEXT = 2200
MAX_HASHTAGS = 30
MAX_MENTIONS = 20
MAX_REMEMBERED = 2000
#: The comments read of one post, 50 at a time: Instagram gives the newest first, the profile the oldest first.
MAX_COMMENTS = 1000
#: How long Instagram is given to read the files before the call gives up, and how often it is asked. A replay takes
#: the same container up where it was.
READY_WITHIN_S = 240.0
ASK_EVERY_S = 5.0
_HASHTAG = re.compile(r"#\w+")
_MENTION = re.compile(r"(?<!\w)@\w+")
_META_ERROR = re.compile(r"\b2207[0-9]{3}\b")

Sleep = Callable[[float], Awaitable[None]]


@dataclass
class Started:
    """A publication whose container exists: what a replay takes up."""

    container: str
    since: datetime
    keys: list[str] = field(default_factory=list)


def _id(post_id: str) -> str:
    value = (post_id or "").strip()
    if not NUMERIC_ID.match(value):
        raise refused("invalid", "`post_id` is an Instagram media id (a number)")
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


def _time(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rows(answer: dict[str, Any]) -> list[dict[str, Any]]:
    data = answer.get("data")
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def _figure(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class Social:
    def __init__(
        self,
        settings: Settings,
        instagram: Instagram,
        storage: Storage,
        clock: Callable[[], datetime] | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.settings = settings
        self.instagram = instagram
        self.storage = storage
        self.clock = clock or (lambda: datetime.now(UTC))
        self.sleep = sleep
        self.published: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.started: OrderedDict[str, Started] = OrderedDict()
        self.day = ""
        self.posts_today = 0

    # ─── reads ───

    async def get_provider(self) -> dict[str, Any]:
        provider: dict[str, Any] = {"instance": self.settings.instance, "provider": "Instagram"}
        if self.settings.entity:
            provider["entity"] = self.settings.entity
        return provider

    async def _me(self, token: str) -> tuple[str, str]:
        """The account's id, the one a publication names, and its username."""
        me = await self.instagram.request(token, "GET", "/me", query={"fields": "user_id,username"})
        account = str(me.get("user_id") or "")
        if not NUMERIC_ID.match(account):
            raise Failure("backend_error", "Instagram did not say whose token this is")
        return account, str(me.get("username") or account)

    async def list_authors(self, token: str) -> dict[str, Any]:
        account, username = await self._me(token)
        return {"authors": [{"author_id": account, "kind": "organization", "name": username}]}

    async def get_post(self, token: str, post_id: str) -> dict[str, Any]:
        """A post of the account: the token reads no other's."""
        media = await self.instagram.request(
            token, "GET", f"/{_id(post_id)}", query={"fields": "id,caption,permalink,timestamp"}
        )
        account, username = await self._me(token)
        known = next((p for p in self.published.values() if p["post_id"] == _id(post_id)), {})
        post: dict[str, Any] = {
            "post_id": _id(post_id),
            "author_id": account,
            "text": str(media.get("caption") or known.get("text") or ""),
            "url": str(media.get("permalink") or _profile(username)),
        }
        if (when := _when(media.get("timestamp"))) is not None:
            post["published_at"] = _time(when)
        return {"post": post}

    async def list_comments(
        self, token: str, post_id: str, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise refused("invalid", "`limit` is 1 to 100")
        start = _cursor(cursor)
        every: list[dict[str, Any]] = []
        query = {"fields": "id,text,username,timestamp", "limit": "50"}
        while len(every) < MAX_COMMENTS:
            answer = await self.instagram.request(token, "GET", f"/{_id(post_id)}/comments", query=query)
            rows = _rows(answer)
            every += rows
            paging = answer.get("paging")
            after = (paging.get("cursors") or {}).get("after") if isinstance(paging, dict) else None
            if not rows or not isinstance(after, str) or not (isinstance(paging, dict) and paging.get("next")):
                break
            query = {**query, "after": after}
        every.sort(key=lambda row: str(row.get("timestamp") or ""))
        page = [_comment(row) for row in every[start : start + limit]]
        following = start + len(page)
        return {
            "comments": page,
            "total": len(every),
            "next_cursor": _next_cursor(following) if page and following < len(every) else None,
        }

    async def get_post_stats(self, token: str, post_id: str) -> dict[str, Any]:
        media_id = _id(post_id)
        media = await self.instagram.request(
            token, "GET", f"/{media_id}", query={"fields": "id,like_count,comments_count"}
        )
        return {
            "stats": {
                "post_id": media_id,
                "as_of": _time(self.clock()),
                "impressions": await self._views(token, media_id),
                "clicks": None,
                "reactions": _figure(media.get("like_count")),
                "comments": _figure(media.get("comments_count")),
                "reposts": None,
            }
        }

    async def _views(self, token: str, media_id: str) -> int | None:
        """How often the post was shown; null without the permission to read insights, which publishing needs not."""
        try:
            answer = await self.instagram.request(token, "GET", f"/{media_id}/insights", query={"metric": "views"})
        except Failure as failure:
            if failure.code == "refused":
                return None
            raise
        for row in _rows(answer):
            values = row.get("values")
            if row.get("name") == "views" and isinstance(values, list) and values and isinstance(values[0], dict):
                return _figure(values[0].get("value"))
        return None

    # ─── writes ───

    async def publish_post(self, action_key: str) -> dict[str, Any]:
        _key(action_key)
        raise Failure(
            "not_supported",
            "Instagram has no post without an image or a video: use `publish_media_post`. Nothing was published",
        )

    async def delete_post(self, action_key: str, post_id: str) -> dict[str, Any]:
        _key(action_key)
        raise Failure(
            "not_supported",
            f"Instagram's API does not delete a post ({_id(post_id)}): a person deletes it in the application",
        )

    async def publish_media_post(
        self, token: str, action_key: str, author_id: str, text: str, media: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """A post over images or a video. Nothing is public until the last step."""
        _key(action_key)
        if (post := self.published.get(action_key)) is not None:
            return {"post_id": post["post_id"], "created": False, "post": post}
        _readable(text)
        files = read_media(media)
        account, username = await self._me(token)
        if (author_id or "").strip() != account:
            raise refused("not_an_author", "the member may publish only as the account of their token")
        started = self.started.get(action_key)
        state = await self._state(token, started.container) if started is not None else ""
        if started is not None and state.startswith("PUBLISHED"):
            media_id = await self._newest(token, account, started.since)
            return await self._done(token, action_key, account, username, text, media_id, created=False)
        if started is None or not state.startswith(("FINISHED", "IN_PROGRESS")):
            self._under_the_ceiling()
            started = await self._start(token, account, text, files, action_key)
        await self._until_ready(token, started)
        media_id = await self._publish(token, account, started)
        self.posts_today += 1
        return await self._done(token, action_key, account, username, text, media_id, created=True)

    async def _start(self, token: str, account: str, text: str, files: list[Media], action_key: str) -> Started:
        """The container of the post, remembered under the action's key as soon as it exists."""
        if (before := self.started.pop(action_key, None)) is not None:
            await self.storage.delete(before.keys)
        started = Started("", self.clock())
        try:
            if len(files) == 1:
                body = {**await self._shown(files[0], started), "caption": text}
                if files[0].video:
                    body["media_type"] = "REELS"
            else:
                children = []
                for file in files:
                    child = {**await self._shown(file, started), "is_carousel_item": True}
                    children.append(await self._container(token, account, child))
                for child_id in children:
                    await self._until_ready(token, Started(child_id, started.since))
                body = {"media_type": "CAROUSEL", "children": ",".join(children), "caption": text}
            started.container = await self._container(token, account, body)
        except Failure:
            await self.storage.delete(started.keys)
            raise
        self.started[action_key] = started
        while len(self.started) > MAX_REMEMBERED:
            self.started.popitem(last=False)
        return started

    async def _shown(self, file: Media, started: Started) -> dict[str, Any]:
        key, address = await self.storage.put(file.content, file.media_type, file.extension)
        started.keys.append(key)
        shown: dict[str, Any] = {"video_url" if file.video else "image_url": address}
        if file.alt_text:
            shown["alt_text"] = file.alt_text
        return shown

    async def _container(self, token: str, account: str, body: dict[str, Any]) -> str:
        made = str((await self.instagram.request(token, "POST", f"/{account}/media", body=body)).get("id") or "")
        if not NUMERIC_ID.match(made):
            raise Failure("backend_error", "Instagram did not say what it made of the file: nothing was published")
        return made

    async def _state(self, token: str, container: str) -> str:
        """`status_code`, and Meta's own error number after it when there is one. An unknown container is `EXPIRED`."""
        try:
            read = await self.instagram.request(token, "GET", f"/{container}", query={"fields": "status_code,status"})
        except Failure as failure:
            if failure.code == "not_found":
                return "EXPIRED"
            raise
        found = _META_ERROR.search(str(read.get("status") or ""))
        return str(read.get("status_code") or "") + (f" {found.group()}" if found else "")

    async def _until_ready(self, token: str, started: Started) -> None:
        waited = 0.0
        while True:
            state = await self._state(token, started.container)
            if state.startswith(("FINISHED", "PUBLISHED")):
                return
            if state.startswith(("ERROR", "EXPIRED")):
                await self.storage.delete(started.keys)
                raise refused(
                    "media_rejected",
                    f"Instagram could not use the file ({state}): an image is from 4:5 to 1.91:1, a reel is an H.264 "
                    "video of 3 seconds to 15 minutes. Nothing was published",
                )
            if waited >= READY_WITHIN_S:
                raise Failure(
                    "backend_error",
                    "Instagram is still reading the file: nothing was published, and trying again goes on from here",
                )
            await self.sleep(ASK_EVERY_S)
            waited += ASK_EVERY_S

    async def _publish(self, token: str, account: str, started: Started) -> str:
        try:
            answer = await self.instagram.request(
                token, "POST", f"/{account}/media_publish", body={"creation_id": started.container}
            )
        except Failure as failure:
            # An answer that was lost says nothing: the container does.
            if failure.code != "backend_error" or not (await self._state(token, started.container)).startswith(
                "PUBLISHED"
            ):
                raise
            return await self._newest(token, account, started.since)
        return str(answer.get("id") or "") or await self._newest(token, account, started.since)

    async def _newest(self, token: str, account: str, since: datetime) -> str:
        """The post a container became, when Instagram did not say: the account's newest, if it is that recent."""
        answer = await self.instagram.request(
            token, "GET", f"/{account}/media", query={"fields": "id,timestamp", "limit": "1"}
        )
        for row in _rows(answer)[:1]:
            when = _when(row.get("timestamp"))
            if when is not None and when >= since - timedelta(minutes=1):
                return str(row.get("id") or "")
        raise Failure("backend_error", "Instagram published the post but did not say which it is: check the account")

    async def _done(
        self,
        token: str,
        action_key: str,
        account: str,
        username: str,
        text: str,
        media_id: str,
        *,
        created: bool,
    ) -> dict[str, Any]:
        """The post is public: from here on nothing may fail the call."""
        post: dict[str, Any] = {"post_id": media_id, "author_id": account, "text": text, "url": _profile(username)}
        post["published_at"] = _time(self.clock())
        try:
            read = await self.instagram.request(token, "GET", f"/{media_id}", query={"fields": "permalink,timestamp"})
            post["url"] = str(read.get("permalink") or post["url"])
            if (when := _when(read.get("timestamp"))) is not None:
                post["published_at"] = _time(when)
        except Failure:
            pass  # the account's page stands for the post's address
        self.published[action_key] = post
        while len(self.published) > MAX_REMEMBERED:
            self.published.popitem(last=False)
        if (started := self.started.pop(action_key, None)) is not None:
            await self.storage.delete(started.keys)
        return {"post_id": media_id, "created": created, "post": post}

    def _under_the_ceiling(self) -> None:
        today = self.clock().strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.posts_today = today, 0
        if self.posts_today >= self.settings.daily_post_limit:
            raise Failure(
                "rate_limited",
                f"this server published {self.posts_today} posts today, its ceiling (`daily_post_limit`): "
                "nothing was sent; tomorrow, or a higher ceiling",
            )


def _key(action_key: str) -> None:
    if not action_key or not action_key.strip():
        raise refused("invalid", "`action_key` is the platform's idempotency key and is required")


def _readable(text: str) -> None:
    """The caption, refused when Instagram would."""
    if not text or not text.strip():
        raise refused("invalid", "`text` is required")
    if len(text) > MAX_TEXT:
        raise refused("too_long", f"Instagram takes at most {MAX_TEXT} characters; this text has {len(text)}")
    if len(_HASHTAG.findall(text)) > MAX_HASHTAGS or len(_MENTION.findall(text)) > MAX_MENTIONS:
        raise refused("invalid", f"Instagram takes at most {MAX_HASHTAGS} hashtags and {MAX_MENTIONS} mentions")


def _profile(username: str) -> str:
    return f"https://www.instagram.com/{username}/"


def _comment(row: dict[str, Any]) -> dict[str, Any]:
    comment: dict[str, Any] = {"comment_id": str(row.get("id") or ""), "text": str(row.get("text") or "")}
    if isinstance(row.get("username"), str) and row["username"]:
        comment["author_name"] = row["username"]
    if (when := _when(row.get("timestamp"))) is not None:
        comment["created_at"] = _time(when)
    return comment
