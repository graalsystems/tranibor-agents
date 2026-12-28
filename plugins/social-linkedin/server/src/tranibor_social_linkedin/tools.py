# SPDX-License-Identifier: Apache-2.0
"""The seven operations of `social/social@1`, on LinkedIn, and one of its own: `publish_media_post`.

What LinkedIn gives, and so what this provider proves:

- **Authors.** The person (`urn:li:person:<id>`, from `/v2/me`, else `/v2/userinfo`) and the pages they administer
  (`organizationAcls`, the roles `ADMINISTRATOR` and `CONTENT_ADMINISTRATOR`, approved). Without the page permission
  the person alone is listed.
- **A person's post without the Community Management API.** It is sent to the versioned Posts API first. When LinkedIn
  refuses it there as forbidden (nothing was created), it goes once to the share API documented for the self-serve
  "Share on LinkedIn" product (`/v2/ugcPosts`), which takes the text as it is written. A deletion does the same.
  Never for a page, and never after any other answer: a post whose fate is unknown is not sent twice.
- **Files.** `publish_media_post` sends images, a document or a video first and the post after (`media.py`), by the
  same two ways. It is a tool of this provider, not of the profile: other networks take other files.
- **Idempotence of a publication.** LinkedIn takes no idempotency key. The server remembers each `action_key` it
  published in its process, and, for a page, also reads the page's latest posts and finds one with the same text
  published in the last 24 hours: a replay after a restart publishes nothing on a page. For a member, LinkedIn lets
  no ordinary application read the member's posts, so a replay after a restart of the server can publish twice:
  the procedure says so.
- **Comments and figures** exist for a page's posts only (`socialActions`, `organizationalEntityShareStatistics`).
  For a member's post they are `not_supported`: LinkedIn grants those reads to few applications.
- **A daily ceiling** of publications in this process (`daily_post_limit`), so a looping workflow cannot flood a page.
"""

from __future__ import annotations

import base64
import binascii
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from .config import Settings
from .errors import Failure, refused
from .linkedin import LinkedIn, urn_path
from .little_text import from_little_text, to_little_text
from .media import Uploads, read_media

PAGE_ROLES = frozenset({"ADMINISTRATOR", "CONTENT_ADMINISTRATOR"})
MAX_TEXT = 3000
MAX_REMEMBERED = 2000
REPLAY_WINDOW = timedelta(hours=24)
DEFAULT_PAGE = 100


def _iso(ms: Any) -> str | None:
    if not isinstance(ms, int) or ms <= 0:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def post_url(urn: str) -> str:
    return f"https://www.linkedin.com/feed/update/{urn}/"


def _check_urn(value: str, what: str, kinds: tuple[str, ...]) -> str:
    value = (value or "").strip()
    if not any(value.startswith(f"urn:li:{kind}:") and len(value) > len(f"urn:li:{kind}:") for kind in kinds):
        raise refused("invalid", f"`{what}` is a LinkedIn id ({', '.join(f'urn:li:{k}:…' for k in kinds)})")
    if len(value) > 200 or not value.isprintable():
        raise refused("invalid", f"`{what}` is not a LinkedIn id")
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


class Social:
    def __init__(self, settings: Settings, linkedin: LinkedIn, clock: Callable[[], datetime] | None = None) -> None:
        self.settings = settings
        self.linkedin = linkedin
        self.uploads = Uploads(linkedin)
        self.clock = clock or (lambda: datetime.now(UTC))
        #: action_key -> the post it published (this process only).
        self.published: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.day = ""
        self.posts_today = 0

    # ─── reads ───

    async def get_provider(self) -> dict[str, Any]:
        provider: dict[str, Any] = {"instance": self.settings.instance, "provider": "LinkedIn"}
        if self.settings.entity:
            provider["entity"] = self.settings.entity
        return provider

    async def _me(self, token: str) -> dict[str, Any]:
        try:
            me = await self.linkedin.json(token, "GET", "/v2/me")
            person, name = (
                me.get("id"),
                " ".join(str(me.get(k) or "") for k in ("localizedFirstName", "localizedLastName")).strip(),
            )
        except Failure as failure:
            if not str(failure).startswith("refused: forbidden"):
                raise
            info = await self.linkedin.json(token, "GET", "/v2/userinfo")
            person, name = info.get("sub"), str(info.get("name") or "").strip()
        if not isinstance(person, str) or not person:
            raise Failure("backend_error", "LinkedIn did not say who the person is")
        return {"author_id": f"urn:li:person:{person}", "kind": "person", "name": name or "LinkedIn member"}

    async def _pages(self, token: str) -> list[dict[str, Any]]:
        try:
            acls = await self.linkedin.json(
                token, "GET", "/rest/organizationAcls", query={"q": "roleAssignee", "state": "APPROVED", "count": "100"}
            )
        except Failure as failure:
            if str(failure).startswith("refused: forbidden"):
                return []  # the application has no page permission: the person alone
            raise
        pages: dict[str, dict[str, Any]] = {}
        for element in acls.get("elements") or []:
            if not isinstance(element, dict) or element.get("role") not in PAGE_ROLES:
                continue
            urn = element.get("organization")
            if not isinstance(urn, str) or not urn.startswith("urn:li:organization:") or urn in pages:
                continue
            identifier = urn.rsplit(":", 1)[1]
            try:
                organisation = await self.linkedin.json(token, "GET", f"/rest/organizations/{quote_id(identifier)}")
                name = str(organisation.get("localizedName") or "").strip()
            except Failure as failure:
                if failure.code in ("rate_limited", "identity_unavailable"):
                    raise
                name = ""
            pages[urn] = {"author_id": urn, "kind": "organization", "name": name or f"LinkedIn page {identifier}"}
        return sorted(pages.values(), key=lambda p: (str(p["name"]).lower(), p["author_id"]))

    async def list_authors(self, token: str) -> dict[str, Any]:
        return {"authors": [await self._me(token), *await self._pages(token)]}

    async def _raw_post(self, token: str, post_id: str) -> dict[str, Any]:
        urn = _check_urn(post_id, "post_id", ("share", "ugcPost"))
        try:
            return await self.linkedin.json(token, "GET", f"/rest/posts/{urn_path(urn)}")
        except Failure as failure:
            if str(failure).startswith("refused: forbidden"):
                raise Failure(
                    "not_supported",
                    "LinkedIn lets this application read a page's posts only; a member's post is not readable here",
                ) from None
            raise

    @staticmethod
    def _post(raw: dict[str, Any], fallback_id: str = "") -> dict[str, Any]:
        urn = str(raw.get("id") or fallback_id)
        post: dict[str, Any] = {
            "post_id": urn,
            "author_id": str(raw.get("author") or ""),
            "text": from_little_text(str(raw.get("commentary") or "")),
            "url": post_url(urn),
        }
        article = (raw.get("content") or {}).get("article") if isinstance(raw.get("content"), dict) else None
        if isinstance(article, dict) and isinstance(article.get("source"), str):
            post["link_url"] = article["source"]
        published = _iso(raw.get("publishedAt")) or _iso(raw.get("createdAt"))
        if published:
            post["published_at"] = published
        return post

    async def get_post(self, token: str, post_id: str) -> dict[str, Any]:
        return {"post": self._post(await self._raw_post(token, post_id), post_id)}

    async def list_comments(
        self, token: str, post_id: str, limit: int = DEFAULT_PAGE, cursor: str | None = None
    ) -> dict[str, Any]:
        if not 1 <= limit <= 100:
            raise refused("invalid", "`limit` is 1 to 100")
        start = _cursor(cursor)
        raw = await self._raw_post(token, post_id)
        if not str(raw.get("author") or "").startswith("urn:li:organization:"):
            raise Failure("not_supported", "LinkedIn gives the comments of a page's posts only")
        page = await self.linkedin.json(
            token,
            "GET",
            f"/rest/socialActions/{urn_path(str(raw.get('id') or post_id))}/comments",
            query={"start": str(start), "count": str(limit)},
        )
        comments = []
        for element in page.get("elements") or []:
            if not isinstance(element, dict):
                continue
            message = element.get("message")
            message = message if isinstance(message, dict) else {}
            comment: dict[str, Any] = {
                "comment_id": str(element.get("commentUrn") or element.get("id") or ""),
                "text": from_little_text(str(message.get("text") or "")),
            }
            name = await self._actor_name(token, element.get("actor"))
            if name:
                comment["author_name"] = name
            created = element.get("created")
            when = _iso(created.get("time")) if isinstance(created, dict) else None
            if when:
                comment["created_at"] = when
            comments.append(comment)
        paging = page.get("paging")
        reported = paging.get("total") if isinstance(paging, dict) else None
        total: int = reported if isinstance(reported, int) else start + len(comments)
        following = start + len(comments)
        return {
            "comments": comments,
            "total": total,
            "next_cursor": _next_cursor(following) if comments and following < total else None,
        }

    async def _actor_name(self, token: str, actor: Any) -> str | None:
        """A page's name; a member's name is not given to this application, so it stays absent."""
        if not isinstance(actor, str) or not actor.startswith("urn:li:organization:"):
            return None
        try:
            organisation = await self.linkedin.json(
                token, "GET", f"/rest/organizations/{quote_id(actor.rsplit(':', 1)[1])}"
            )
        except Failure as failure:
            if failure.code in ("rate_limited", "identity_unavailable"):
                raise
            return None
        name = str(organisation.get("localizedName") or "").strip()
        return name or None

    async def get_post_stats(self, token: str, post_id: str) -> dict[str, Any]:
        raw = await self._raw_post(token, post_id)
        author = str(raw.get("author") or "")
        if not author.startswith("urn:li:organization:"):
            raise Failure("not_supported", "LinkedIn gives the figures of a page's posts only")
        urn = str(raw.get("id") or post_id)
        kind = "ugcPosts" if urn.startswith("urn:li:ugcPost:") else "shares"
        query = f"q=organizationalEntity&organizationalEntity={urn_path(author)}&{kind}=List({urn_path(urn)})"
        body = await self.linkedin.json(token, "GET", "/rest/organizationalEntityShareStatistics", query=query)
        elements = body.get("elements") or []
        figures = elements[0].get("totalShareStatistics") if elements and isinstance(elements[0], dict) else None
        figures = figures if isinstance(figures, dict) else {}

        def figure(name: str) -> int | None:
            value = figures.get(name)
            return value if isinstance(value, int) else None

        return {
            "stats": {
                "post_id": urn,
                "as_of": self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
                "impressions": figure("impressionCount"),
                "clicks": figure("clickCount"),
                "reactions": figure("likeCount"),
                "comments": figure("commentCount"),
                "reposts": figure("shareCount"),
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

    async def _same_post_on_the_page(
        self, token: str, author: str, commentary: str, shows: str | None
    ) -> dict[str, Any] | None:
        """A post of `author` with this exact commentary and the same kind of content (`shows`: `article`, `media`,
        `multiImage` or nothing) in the last 24 hours, when LinkedIn lets us read them."""
        if not author.startswith("urn:li:organization:"):
            return None
        try:
            latest = await self.linkedin.json(
                token,
                "GET",
                "/rest/posts",
                query={"q": "author", "author": author, "count": "20", "sortBy": "LAST_MODIFIED"},
            )
        except Failure as failure:
            if failure.code in ("rate_limited", "identity_unavailable"):
                raise
            return None
        since = self.clock() - REPLAY_WINDOW
        for element in latest.get("elements") or []:
            if not isinstance(element, dict) or element.get("commentary") != commentary:
                continue
            content = element.get("content")
            if (next(iter(content), None) if isinstance(content, dict) else None) != shows:
                continue  # the same words over something else: another post
            created = element.get("createdAt")
            if isinstance(created, int) and datetime.fromtimestamp(created / 1000, tz=UTC) >= since:
                return element
        return None

    async def publish_post(
        self, token: str, action_key: str, author_id: str, text: str, link: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if (already := self._already(action_key)) is not None:
            return already
        author = self._readable(author_id, text)
        article: dict[str, Any] | None = None
        if link is not None:
            url = str(link.get("url") or "")
            if not url.startswith("https://") or len(url) > 2000:
                raise refused("invalid", "`link.url` is an https address")
            title = str(link.get("title") or "").strip()
            if not title:
                raise refused("title_required", "LinkedIn shows a link as a card with a title: give `link.title`")
            article = {"source": url, "title": title[:200]}
            if link.get("description"):
                article["description"] = str(link["description"])[:300]

        async def versioned() -> dict[str, Any] | None:
            return None if article is None else {"article": article}

        async def share() -> dict[str, Any]:
            if article is None:
                return {"shareMediaCategory": "NONE"}
            card = {"status": "READY", "originalUrl": article["source"], "title": {"text": article["title"]}}
            if "description" in article:
                card["description"] = {"text": article["description"]}
            return {"shareMediaCategory": "ARTICLE", "media": [card]}

        shows = None if article is None else "article"
        return await self._publish(token, action_key, author, text, shows, versioned, share, article)

    async def publish_media_post(
        self, token: str, action_key: str, author_id: str, text: str, media: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """A post over images, a document or a video. The files go first: a post that fails leaves nothing public."""
        if (already := self._already(action_key)) is not None:
            return already
        author = self._readable(author_id, text)
        files = read_media(media)
        return await self._publish(
            token,
            action_key,
            author,
            text,
            "multiImage" if len(files) > 1 else "media",
            lambda: self.uploads.versioned(token, author, files),
            lambda: self.uploads.share(token, author, files),
        )

    def _already(self, action_key: str) -> dict[str, Any] | None:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        post = self.published.get(action_key)
        return None if post is None else {"post_id": post["post_id"], "created": False, "post": post}

    @staticmethod
    def _readable(author_id: str, text: str) -> str:
        """The author, once it and the text are ones LinkedIn could take."""
        author = _check_urn(author_id, "author_id", ("person", "organization"))
        if not text or not text.strip():
            raise refused("invalid", "`text` is required")
        if len(text) > MAX_TEXT:
            raise refused("too_long", f"LinkedIn takes at most {MAX_TEXT} characters; this text has {len(text)}")
        return author

    async def _publish(
        self,
        token: str,
        action_key: str,
        author: str,
        text: str,
        shows: str | None,
        versioned: Callable[[], Awaitable[dict[str, Any] | None]],
        share: Callable[[], Awaitable[dict[str, Any]]],
        article: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        authors = {a["author_id"] for a in (await self.list_authors(token))["authors"]}
        if author not in authors:
            raise refused("not_an_author", "the person may not publish as this author on LinkedIn (see `list_authors`)")
        commentary = to_little_text(text)
        existing = await self._same_post_on_the_page(token, author, commentary, shows)
        if existing is not None:
            post = self._post(existing)
            self._remember(action_key, post)
            return {"post_id": post["post_id"], "created": False, "post": post}
        self._count_a_post()
        response = await self._send_post(token, author, text, commentary, versioned, share)
        urn = response.headers.get("x-restli-id") or response.headers.get("x-linkedin-id") or ""
        if not urn.startswith(("urn:li:share:", "urn:li:ugcPost:")):
            raise Failure("backend_error", "LinkedIn published but did not say the post's id: check the page")
        post = {"post_id": urn, "author_id": author, "text": text, "url": post_url(urn)}
        if article is not None:
            post["link_url"] = article["source"]
        post["published_at"] = self.clock().strftime("%Y-%m-%dT%H:%M:%SZ")
        self._remember(action_key, post)
        return {"post_id": urn, "created": True, "post": post}

    async def _send_post(
        self,
        token: str,
        author: str,
        text: str,
        commentary: str,
        versioned: Callable[[], Awaitable[dict[str, Any] | None]],
        share: Callable[[], Awaitable[dict[str, Any]]],
    ) -> httpx.Response:
        body: dict[str, Any] = {
            "author": author,
            "commentary": commentary,
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        try:
            if (content := await versioned()) is not None:
                body["content"] = content
            return await self.linkedin.request(token, "POST", "/rest/posts", body=body)
        except Failure as failure:
            if not (author.startswith("urn:li:person:") and str(failure).startswith("refused: forbidden")):
                raise
        shared = {"shareCommentary": {"text": text}, **await share()}
        return await self.linkedin.request(
            token,
            "POST",
            "/v2/ugcPosts",
            body={
                "author": author,
                "lifecycleState": "PUBLISHED",
                "specificContent": {"com.linkedin.ugc.ShareContent": shared},
                "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
            },
        )

    async def _send_deletion(self, token: str, urn: str, author: str) -> None:
        try:
            await self.linkedin.request(token, "DELETE", f"/rest/posts/{urn_path(urn)}")
        except Failure as failure:
            if author.startswith("urn:li:organization:") or not str(failure).startswith("refused: forbidden"):
                raise
            await self.linkedin.request(token, "DELETE", f"/v2/ugcPosts/{urn_path(urn)}")

    def _remember(self, action_key: str, post: dict[str, Any]) -> None:
        self.published[action_key] = post
        while len(self.published) > MAX_REMEMBERED:
            self.published.popitem(last=False)

    async def delete_post(self, token: str, action_key: str, post_id: str, reason: str | None = None) -> dict[str, Any]:
        if not action_key or not action_key.strip():
            raise refused("invalid", "`action_key` is the platform's idempotency key and is required")
        if reason is not None and len(reason) > 500:
            raise refused("invalid", "`reason` is at most 500 characters")
        urn = _check_urn(post_id, "post_id", ("share", "ugcPost"))
        authors = {a["author_id"] for a in (await self.list_authors(token))["authors"]}
        remembered = next((p for p in self.published.values() if p["post_id"] == urn), None)
        if remembered is not None:
            author = remembered["author_id"]
        else:
            try:
                author = str((await self._raw_post(token, urn)).get("author") or "")
            except Failure as failure:
                if failure.code == "not_found":
                    return {"post_id": urn, "deleted": False}
                if failure.code != "not_supported":
                    raise
                author = ""  # a member's post, unreadable here: LinkedIn itself refuses another member's
        if author and author not in authors:
            raise refused("not_an_author", "the post's author is not one the person may publish as")
        try:
            await self._send_deletion(token, urn, author)
        except Failure as failure:
            if failure.code == "not_found":
                return {"post_id": urn, "deleted": False}
            raise
        return {"post_id": urn, "deleted": True}


def quote_id(identifier: str) -> str:
    if not identifier.isdigit():
        raise Failure("backend_error", "LinkedIn returned a page id that is not a number")
    return identifier
