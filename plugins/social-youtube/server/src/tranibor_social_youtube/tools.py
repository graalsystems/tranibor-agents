# SPDX-License-Identifier: Apache-2.0
"""The seven operations of `social/social@1`, on YouTube, and one of its own: `publish_video`.

What YouTube gives, and so what this provider proves:

- **Authors.** The channels of the Google account the person connected (`kind: organization`).
- **A post is a video.** The API writes no text post, so `publish_post` is `not_supported`, always.
- **A file YouTube cannot read is taken away.** YouTube reads a video after it has it. The server waits a little: a
  video YouTube refuses is deleted and the call fails; one still being read is answered as published, which it is.
- **Idempotence.** YouTube takes no idempotency key. The server remembers each `action_key` it published in its process,
  and finds on the channel a video of the last 24 hours with the same title and description: a replay after a restart
  publishes nothing.
- **Comments**: the threads' first comments, the 500 most recent, oldest first. Replies are not read.
- **Figures**: views as impressions, likes as reactions, comments; YouTube gives no click and no repost (null).
- **A daily ceiling** of publications in this process (`daily_post_limit`): a looping workflow cannot flood a channel.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from .config import Settings
from .errors import Failure, refused
from .youtube import YouTube

Privacy = Literal["public", "unlisted", "private"]

#: What `video` looks like, in the descriptor and in the tool's own schema.
FILE_PATTERN = "^data:video/mp4;base64,"
MAX_TITLE = 100
MAX_DESCRIPTION = 5000
MAX_TAGS = 500
MAX_REMEMBERED = 2000
REPLAY_WINDOW = timedelta(hours=24)
DEFAULT_PAGE = 100
COMMENT_PAGES = 5
#: How long YouTube is given to say it cannot read a file, and how often it is asked.
READ_WITHIN_S = 60.0
ASK_EVERY_S = 5.0
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_CHANNEL_ID = re.compile(r"^UC[A-Za-z0-9_-]{22}$")


def video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _time(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_time(value: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else None


def _figure(value: Any) -> int | None:
    """YouTube writes its counts as strings."""
    return int(value) if isinstance(value, str) and value.isdigit() else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _items(answer: dict[str, Any]) -> list[dict[str, Any]]:
    items = answer.get("items")
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _id(post_id: str) -> str:
    value = (post_id or "").strip()
    if not _VIDEO_ID.match(value):
        raise refused("invalid", "`post_id` is a YouTube video id, 11 characters")
    return value


def _cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode()).decode()
    except (binascii.Error, UnicodeDecodeError, ValueError):
        decoded = ""
    if not re.fullmatch(r"start:[0-9]{1,6}", decoded):
        raise refused("bad_cursor", "hand back the previous page's `next_cursor` as it came")
    return int(decoded[6:])


def _next_cursor(start: int) -> str:
    return base64.urlsafe_b64encode(f"start:{start}".encode()).decode()


def read_video(value: str) -> bytes:
    """The video, judged by its first bytes as well as by its declared type. Nothing is written to disk."""
    if not re.match(FILE_PATTERN, value or ""):
        raise refused("invalid", "`video` is an MP4 file, given whole")
    try:
        content = base64.b64decode(value.partition(",")[2], validate=True)
    except (binascii.Error, ValueError):
        raise refused("invalid", "`video` is not valid base64") from None
    if content[4:8] != b"ftyp":
        raise refused("invalid", "`video` is not the MP4 file it says it is")
    return content


def _texts(title: str, description: str, tags: list[str]) -> tuple[str, str, list[str]]:
    title, description = (title or "").strip(), (description or "").strip()
    if not title:
        raise refused("title_required", "YouTube shows a video under its title: give `title`")
    if len(title) > MAX_TITLE:
        raise refused("too_long", f"YouTube takes a title of at most {MAX_TITLE} characters; this one has {len(title)}")
    if len(description) > MAX_DESCRIPTION:
        raise refused("too_long", f"YouTube takes a description of at most {MAX_DESCRIPTION} characters")
    if re.search("[<>]", title + description):
        raise refused("invalid", "YouTube takes no `<` and no `>` in a title or a description")
    # YouTube counts a comma between two tags, and quotes around a tag that holds a space.
    counted = sum(len(tag) + (2 if " " in tag else 0) for tag in tags) + max(len(tags) - 1, 0)
    if counted > MAX_TAGS:
        raise refused("too_long", f"YouTube takes at most {MAX_TAGS} characters of tags; these make {counted}")
    if any(not tag.strip() or re.search("[<>,]", tag) for tag in tags):
        raise refused("invalid", "a tag is a word or a few, without `<`, `>` or a comma")
    return title, description, tags


class Social:
    def __init__(self, settings: Settings, youtube: YouTube, clock: Callable[[], datetime] | None = None) -> None:
        self.settings = settings
        self.youtube = youtube
        self.clock = clock or (lambda: datetime.now(UTC))
        #: action_key -> what it published (this process only).
        self.published: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.day = ""
        self.posts_today = 0

    # ─── reads ───

    async def get_provider(self) -> dict[str, Any]:
        provider: dict[str, Any] = {"instance": self.settings.instance, "provider": "YouTube"}
        if self.settings.entity:
            provider["entity"] = self.settings.entity
        return provider

    async def _channels(self, token: str) -> dict[str, dict[str, Any]]:
        answer = await self.youtube.list(token, "channels", part="snippet,contentDetails", mine="true", maxResults="50")
        channels = {str(item.get("id")): item for item in _items(answer) if _CHANNEL_ID.match(str(item.get("id")))}
        if not channels:
            raise refused("no_channel", "this Google account has no YouTube channel: create one, then connect again")
        return channels

    async def list_authors(self, token: str) -> dict[str, Any]:
        return {
            "authors": [
                {
                    "author_id": channel_id,
                    "kind": "organization",
                    "name": str(_dict(channel.get("snippet")).get("title") or "YouTube channel"),
                }
                for channel_id, channel in (await self._channels(token)).items()
            ]
        }

    async def _video(self, token: str, post_id: str, part: str = "snippet") -> dict[str, Any]:
        video_id = _id(post_id)
        found = _items(await self.youtube.list(token, "videos", part=part, id=video_id))
        if not found:
            raise Failure("not_found", "YouTube has no such video, or the person may not see it", 404)
        return found[0]

    @staticmethod
    def _post(video_id: str, snippet: dict[str, Any]) -> dict[str, Any]:
        texts = [str(snippet.get(name) or "") for name in ("title", "description")]
        post: dict[str, Any] = {
            "post_id": video_id,
            "author_id": str(snippet.get("channelId") or ""),
            "text": "\n\n".join(text for text in texts if text),
            "url": video_url(video_id),
        }
        published = _read_time(snippet.get("publishedAt"))
        if published:
            post["published_at"] = _time(published)
        return post

    async def get_post(self, token: str, post_id: str) -> dict[str, Any]:
        video = await self._video(token, post_id)
        return {"post": self._post(_id(post_id), _dict(video.get("snippet")))}

    async def list_comments(
        self, token: str, post_id: str, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise refused("invalid", "`limit` is 1 to 100")
        start = _cursor(cursor)
        video_id = _id(post_id)
        threads: list[dict[str, Any]] = []
        page: dict[str, str] = {}
        for _ in range(COMMENT_PAGES):
            answer = await self.youtube.list(
                token,
                "commentThreads",
                part="snippet",
                videoId=video_id,
                order="time",
                textFormat="plainText",
                maxResults="100",
                **page,
            )
            threads += _items(answer)
            following = answer.get("nextPageToken")
            if not isinstance(following, str) or not following:
                break
            page = {"pageToken": following}
        threads.reverse()  # YouTube gives the newest first
        held = [self._comment(thread) for thread in threads]
        until = start + limit
        return {
            "comments": held[start:until],
            "total": len(held),
            "next_cursor": _next_cursor(until) if until < len(held) else None,
        }

    @staticmethod
    def _comment(thread: dict[str, Any]) -> dict[str, Any]:
        top = _dict(_dict(thread.get("snippet")).get("topLevelComment"))
        snippet = _dict(top.get("snippet"))
        comment = {
            "comment_id": str(top.get("id") or thread.get("id") or ""),
            "text": str(snippet.get("textDisplay") or ""),
        }
        if name := str(snippet.get("authorDisplayName") or "").strip():
            comment["author_name"] = name
        if when := _read_time(snippet.get("publishedAt")):
            comment["created_at"] = _time(when)
        return comment

    async def get_post_stats(self, token: str, post_id: str) -> dict[str, Any]:
        figures = _dict((await self._video(token, post_id, "statistics")).get("statistics"))
        return {
            "stats": {
                "post_id": _id(post_id),
                "as_of": _time(self.clock()),
                "impressions": _figure(figures.get("viewCount")),
                "clicks": None,
                "reactions": _figure(figures.get("likeCount")),
                "comments": _figure(figures.get("commentCount")),
                "reposts": None,
            }
        }

    # ─── writes ───

    async def publish_post(self) -> dict[str, Any]:
        raise Failure(
            "not_supported",
            "YouTube's API publishes videos, never a text alone: use `publish_video`. Nothing was published",
        )

    def _count_a_post(self) -> None:
        today = self.clock().strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.posts_today = today, 0
        if self.posts_today >= self.settings.daily_post_limit:
            raise Failure(
                "rate_limited",
                f"this server published {self.posts_today} videos today, its ceiling (`daily_post_limit`): "
                "nothing was sent; tomorrow, or a higher ceiling",
            )
        self.posts_today += 1

    async def _same_video(self, token: str, channel: dict[str, Any], title: str, text: str) -> dict[str, Any] | None:
        """A video of the last 24 hours on the channel with this title and this description."""
        uploads = _dict(_dict(channel.get("contentDetails")).get("relatedPlaylists")).get("uploads")
        if not isinstance(uploads, str) or not uploads:
            return None
        try:
            latest = await self.youtube.list(
                token, "playlistItems", part="snippet", playlistId=uploads, maxResults="50"
            )
        except Failure as failure:
            if failure.code == "not_found":
                return None  # a channel without a video yet has no list of them
            raise
        since = self.clock() - REPLAY_WINDOW
        for item in _items(latest):
            snippet = _dict(item.get("snippet"))
            when, video_id = _read_time(snippet.get("publishedAt")), _dict(snippet.get("resourceId")).get("videoId")
            same = (str(snippet.get("title") or ""), str(snippet.get("description") or "")) == (title, text)
            if same and when and when >= since and isinstance(video_id, str):
                return self._post(video_id, snippet)
        return None

    async def publish_video(
        self,
        token: str,
        action_key: str,
        author_id: str,
        title: str,
        description: str,
        video: str,
        privacy: Privacy = "public",
        tags: list[str] | None = None,
        made_for_kids: bool = False,
        synthetic_media: bool = False,
    ) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        if (already := self.published.get(action_key)) is not None:
            return {**already, "created": False}
        title, description, tags = _texts(title, description, tags or [])
        content = read_video(video)
        channel = (await self._channels(token)).get(author_id)
        if channel is None:
            raise refused("not_an_author", "the person may not publish on this channel (see `list_authors`)")
        existing = await self._same_video(token, channel, title, description)
        if existing is not None:
            found = await self._video(token, existing["post_id"], "status")
            shown = str(_dict(found.get("status")).get("privacyStatus") or privacy)
            return self._remember(
                action_key, {"post_id": existing["post_id"], "privacy": shown, "post": existing}, False
            )
        self._count_a_post()
        made = await self.youtube.insert_video(
            token,
            {
                "snippet": {
                    "title": title,
                    "description": description,
                    "tags": tags,
                    "categoryId": self.settings.category,
                },
                "status": {
                    "privacyStatus": privacy,
                    "selfDeclaredMadeForKids": made_for_kids,
                    "containsSyntheticMedia": synthetic_media,
                },
            },
            content,
        )
        video_id = str(made.get("id") or "")
        if not _VIDEO_ID.match(video_id):
            raise Failure("backend_error", "YouTube published but did not say the video's id: check the channel")
        snippet = {"title": title, "description": description, "publishedAt": _time(self.clock())}
        post = self._post(video_id, {**snippet, **_dict(made.get("snippet")), "channelId": author_id})
        # A channel's own settings may keep a new video private, whatever was asked: the answer says what is true.
        shown = str(_dict(made.get("status")).get("privacyStatus") or privacy)
        # Remembered before the wait: a replay during it finds this video and sends no other.
        result = self._remember(action_key, {"post_id": video_id, "privacy": shown, "post": post}, True)
        await self._readable(token, action_key, video_id)
        return result

    async def _readable(self, token: str, action_key: str, video_id: str) -> None:
        """Waits a little for YouTube to read the file. One it refuses is taken away: nobody could ever watch it."""
        waited = 0.0
        while True:
            try:
                status = _dict((await self._video(token, video_id, "status")).get("status"))
            except Failure:
                return  # the video is there; only the question failed
            state = status.get("uploadStatus")
            if state in ("failed", "rejected"):
                why = str(status.get("failureReason") or status.get("rejectionReason") or "no reason given")[:60]
                self.published.pop(action_key, None)
                try:
                    await self.youtube.delete_video(token, video_id)
                except Failure as failure:
                    if failure.code != "not_found":
                        raise refused(
                            "media_rejected",
                            f"YouTube refused the video ({why}) and it could not be deleted: {video_id}",
                        ) from None
                raise refused("media_rejected", f"YouTube refused the video ({why}): it was deleted")
            if state != "uploaded" or waited >= READ_WITHIN_S:
                return
            await self.youtube.sleep(ASK_EVERY_S)
            waited += ASK_EVERY_S

    def _remember(self, action_key: str, result: dict[str, Any], created: bool) -> dict[str, Any]:
        self.published[action_key] = result
        while len(self.published) > MAX_REMEMBERED:
            self.published.popitem(last=False)
        return {**result, "created": created}

    async def delete_post(self, token: str, action_key: str, post_id: str, reason: str | None = None) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        if reason is not None and len(reason) > 500:
            raise refused("invalid", "`reason` is at most 500 characters")
        video_id = _id(post_id)
        try:
            owner = _dict((await self._video(token, video_id)).get("snippet")).get("channelId")
            if owner not in await self._channels(token):
                raise refused("not_an_author", "the video is on a channel the person may not publish on")
            await self.youtube.delete_video(token, video_id)
        except Failure as failure:
            if failure.code == "not_found":
                return {"post_id": video_id, "deleted": False}
            raise
        return {"post_id": video_id, "deleted": True}
