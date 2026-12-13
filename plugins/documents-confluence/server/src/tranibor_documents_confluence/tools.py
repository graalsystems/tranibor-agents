# SPDX-License-Identifier: Apache-2.0
"""The profile's four tools (`documents/documents@1`), over Confluence Cloud with the person's own credentials.

What makes it permission-exact: every call is made with the credentials of the person it is for (their email and API
token, HTTP Basic), and Confluence's own permissions decide what comes back: the spaces, the page restrictions and
the space permissions all apply to that person, at each call. The server holds no index, no cache and no copy, so
there is nothing that could answer for someone else or outlive a right withdrawn. It adds only limits:

- at most `MAX_ITEMS` (20) hits, snippets of at most `SNIPPET_CHARS` (300) characters of plain text (Confluence's
  highlight markers removed), titles and names clipped, a page's text at most `max_chars` at a time;
- the agent's words are reduced to words and quoted one by one into the CQL query (`cql.py`), the restrictions are
  built by the server;
- an id is decoded and checked before it reaches a URL (`ids.py`).

Search finds pages and blog posts: the two kinds whose text can be read here. An attachment is not searched.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from pydantic import BaseModel

from . import cql, ids, markdown
from .confluence import Confluence
from .errors import Failure, invalid
from .member import Credentials

MAX_ITEMS = 20
MAX_CONTAINERS = 50
SNIPPET_CHARS = 300
FIELD_CHARS = 300
URL_CHARS = 2000
MAX_QUERY = 500
MAX_CONTAINER_QUERY = 100
MIN_CHARS, MAX_CHARS, DEFAULT_CHARS = 1000, 60000, 20000
#: Spaces asked per request (Confluence's own maximum), and how many requests a listing makes at most.
SPACE_PAGE = 250
MAX_SPACE_PAGES = 8
READABLE = ("current", "archived")

PRODUCT = "Confluence Cloud"
NAME = "documents-confluence"
MIME = "text/html"
CAPABILITIES = [
    "search",
    "read",
    "list_containers",
    "filter_by_container",
    "filter_by_modified_after",
    "acts_as_user",
    "read:html",
]

_TAG = re.compile(r"<[^>]*>")
_BLANK = re.compile(r"\s+")
_HIGHLIGHT = re.compile(r"@@@(?:end)?hl@@@")
_CURSOR = re.compile(r"^[A-Za-z0-9_=+/.:%-]{1,2000}$")


class Item(BaseModel):
    id: str
    title: str
    url: str
    container: str | None = None
    snippet: str
    modified_at: str | None = None
    author: str | None = None
    mime: str | None = None


class Found(BaseModel):
    items: list[Item]
    truncated: bool


class Document(BaseModel):
    id: str
    title: str
    url: str
    mime: str | None = None
    text: str
    truncated: bool
    next_offset: int | None = None
    modified_at: str | None = None


class Container(BaseModel):
    id: str
    name: str
    url: str


class Containers(BaseModel):
    items: list[Container]


class Provider(BaseModel):
    name: str
    product: str
    capabilities: list[str]


def clip(value: object, limit: int) -> str | None:
    """Text from Confluence, as one line, at most `limit` characters; `None` when there is none."""
    if not isinstance(value, str):
        return None
    text = _BLANK.sub(" ", _HIGHLIGHT.sub("", value)).strip()
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


def snippet_of(excerpt: object) -> str:
    """Confluence's excerpt as plain text: its highlight markers removed, any markup dropped, entities decoded."""
    if not isinstance(excerpt, str):
        return ""
    return clip(html.unescape(_TAG.sub(" ", _HIGHLIGHT.sub("", excerpt))), SNIPPET_CHARS) or ""


def moment_of(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def dig(value: object, *keys: str) -> object:
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value


class Tools:
    def __init__(self, confluence: Confluence) -> None:
        self.confluence = confluence

    def link(self, path: object) -> str | None:
        """An address of this site from a path Confluence gave (`/spaces/ENG/pages/123/Title`): never another host."""
        text = clip(path, URL_CHARS)
        if text is None or not text.startswith("/") or text.startswith("//") or "\\" in text or " " in text:
            return None
        path = text.removeprefix("/wiki") if text.startswith("/wiki/") else text
        return f"{self.confluence.base_url}{path}"

    # ---- get_provider ---------------------------------------------------------------------------

    def get_provider(self) -> Provider:
        return Provider(name=NAME, product=PRODUCT, capabilities=list(CAPABILITIES))

    # ---- search_documents -----------------------------------------------------------------------

    async def search_documents(
        self,
        who: Credentials,
        query: str,
        limit: int = 10,
        container: str | None = None,
        modified_after: str | None = None,
    ) -> Found:
        if not 1 <= len(query) <= MAX_QUERY:
            raise invalid(f"query is 1 to {MAX_QUERY} characters")
        if not 1 <= limit <= MAX_ITEMS:
            raise invalid(f"limit is 1 to {MAX_ITEMS}")
        after = cql.parse_moment(modified_after) if modified_after is not None else None
        statement = cql.build(query, space=container, modified_after=after)
        if container is not None:
            await self._space(who, container)
        answer = await self.confluence.get(
            who,
            "/rest/api/search",
            {
                "cql": statement,
                "limit": str(limit + 1),
                "excerpt": "highlight",
                "expand": "content.version",
                "includeArchivedSpaces": "false",
            },
        )
        results = answer.get("results")
        hits = [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []
        items: list[Item] = []
        seen: set[str] = set()
        for hit in hits:
            item = self._item(hit, after)
            if item is not None and item.id not in seen:
                seen.add(item.id)
                items.append(item)
        more = dig(answer, "_links", "next") is not None
        return Found(items=items[:limit], truncated=len(items) > limit or more)

    async def _space(self, who: Credentials, key: str) -> dict[str, Any]:
        """The space `key`, as the person sees it: `not_found` for one that does not exist or they may not see."""
        key = ids.check_space(key)
        answer = await self.confluence.get(who, "/api/v2/spaces", {"keys": key, "limit": "1", "status": "current"})
        found = answer.get("results")
        space = found[0] if isinstance(found, list) and found and isinstance(found[0], dict) else None
        if space is None:
            raise Failure("not_found", "no such container, or the person may not see it")
        return space

    def _item(self, hit: dict[str, Any], after: datetime | None) -> Item | None:
        raw = hit.get("content")
        content: dict[str, Any] = raw if isinstance(raw, dict) else {}
        kind, content_id = content.get("type"), content.get("id")
        if kind not in ("page", "blogpost") or not isinstance(content_id, (str, int)):
            return None
        identifier = ids.encode(str(kind), str(content_id))
        title = clip(content.get("title"), FIELD_CHARS) or clip(hit.get("title"), FIELD_CHARS)
        url = self.link(hit.get("url")) or self.link(dig(content, "_links", "webui"))
        if identifier is None or not title or url is None:
            return None
        stamp = hit.get("lastModified") or dig(content, "version", "when")
        modified = moment_of(stamp)
        if after is not None and (modified is None or modified <= after):
            return None
        return Item(
            id=identifier,
            title=title,
            url=url,
            container=clip(dig(hit, "resultGlobalContainer", "title"), FIELD_CHARS)
            or clip(dig(hit, "space", "name"), FIELD_CHARS)
            or clip(dig(content, "space", "name"), FIELD_CHARS),
            snippet=snippet_of(hit.get("excerpt")),
            modified_at=clip(stamp, 40),
            author=clip(dig(content, "version", "by", "displayName"), FIELD_CHARS),
            mime=MIME,
        )

    # ---- read_document --------------------------------------------------------------------------

    async def read_document(
        self, who: Credentials, identifier: str, max_chars: int = DEFAULT_CHARS, offset: int = 0
    ) -> Document:
        if not MIN_CHARS <= max_chars <= MAX_CHARS:
            raise invalid(f"max_chars is {MIN_CHARS} to {MAX_CHARS}")
        if offset < 0:
            raise invalid("offset is 0 or more")
        kind, content_id = ids.decode(identifier)
        path = f"/api/v2/{'pages' if kind == 'page' else 'blogposts'}/{quote(content_id, safe='')}"
        page = await self.confluence.get(who, path, {"body-format": "export_view"})
        body = dig(page, "body", "export_view", "value")
        if not isinstance(body, str) or not body.strip():
            # A site that gives no rendered body gives the stored one, which the converter reads as well.
            page = await self.confluence.get(who, path, {"body-format": "storage"})
            body = dig(page, "body", "storage", "value")
        if dig(page, "status") not in READABLE:
            raise Failure("not_found", "no such page, or the person may not see it")
        title = clip(page.get("title"), FIELD_CHARS) or "page"
        url = self.link(dig(page, "_links", "webui"))
        if url is None:
            raise Failure("upstream_error", "Confluence gave no address for the page")
        text = markdown.html_to_markdown(body, self.confluence.site) if isinstance(body, str) else ""
        text = text or "_(the page is empty)_"
        part = text[offset : offset + max_chars]
        more = offset + len(part) < len(text)
        return Document(
            id=identifier,
            title=title,
            url=url,
            mime=MIME,
            text=part,
            truncated=more,
            next_offset=offset + len(part) if more else None,
            modified_at=clip(dig(page, "version", "createdAt"), 40),
        )

    # ---- list_containers ------------------------------------------------------------------------

    async def list_containers(self, who: Credentials, query: str | None = None, limit: int = 20) -> Containers:
        if not 1 <= limit <= MAX_CONTAINERS:
            raise invalid(f"limit is 1 to {MAX_CONTAINERS}")
        if query is not None and not 1 <= len(query) <= MAX_CONTAINER_QUERY:
            raise invalid(f"query is 1 to {MAX_CONTAINER_QUERY} characters")
        wanted = [w.lower() for w in cql.words(query)] if query is not None else []
        if query is not None and not wanted:
            raise invalid("the query holds no word to look for")
        found: list[Container] = []
        seen: set[str] = set()
        cursor: str | None = None
        for _ in range(MAX_SPACE_PAGES):
            params = {"limit": str(SPACE_PAGE if wanted else limit), "status": "current", "sort": "name"}
            if cursor is not None:
                params["cursor"] = cursor
            answer = await self.confluence.get(who, "/api/v2/spaces", params)
            results = answer.get("results")
            for space in results if isinstance(results, list) else []:
                container = self._container(space)
                if container is None or container.id in seen:
                    continue
                label = f"{container.name} {container.id}".lower()
                if all(word in label for word in wanted):
                    seen.add(container.id)
                    found.append(container)
            cursor = _next_cursor(answer)
            if len(found) >= limit or cursor is None:
                break
        return Containers(items=found[:limit])

    def _container(self, space: object) -> Container | None:
        if not isinstance(space, dict):
            return None
        key, name = space.get("key"), clip(space.get("name"), FIELD_CHARS)
        url = self.link(dig(space, "_links", "webui"))
        if not (isinstance(key, str) and ids.space_ok(key) and name and url):
            return None
        return Container(id=key, name=name, url=url)


def _next_cursor(answer: dict[str, Any]) -> str | None:
    """The cursor of the next page of a v2 listing, from its `_links.next` (a relative address); `None` at the end.
    Only the cursor is taken: the next request is built here, never from an address Confluence gave."""
    nxt = dig(answer, "_links", "next")
    if not isinstance(nxt, str):
        return None
    values = parse_qs(urlsplit(nxt).query).get("cursor")
    cursor = values[0] if values else None
    return cursor if cursor is not None and _CURSOR.fullmatch(cursor) else None
