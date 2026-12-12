# SPDX-License-Identifier: Apache-2.0
"""The profile's four tools (`documents/documents@1`), over Graph with the person's token.

What makes it permission-exact: every call is made with the token of the person it is for, and Graph's own
security trimming decides what comes back; the server holds no index, no cache and no copy, so there is nothing
that could answer for someone else or outlive a right withdrawn. It adds only limits:

- at most `MAX_ITEMS` (20) hits, snippets of at most `SNIPPET_CHARS` (300) characters of plain text (Graph's
  highlight markup removed), titles and names clipped, a document's text at most `max_chars` at a time;
- the agent's words are quoted one by one into the KQL query (`kql.py`), the restrictions are built by the server;
- an id is decoded and checked before it reaches a URL (`ids.py`).

Reading a document's text is limited by egress, not by choice: see `workbook.py`. Only Excel workbooks (`.xlsx`)
are read; every other file answers `unsupported_format`.
"""

from __future__ import annotations

import html
import mimetypes
import re
from datetime import datetime
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel

from . import ids, kql, workbook
from .errors import Failure, invalid
from .graph import Graph

MAX_ITEMS = 20
MAX_CONTAINERS = 50
SNIPPET_CHARS = 300
FIELD_CHARS = 300
URL_CHARS = 2000
MAX_QUERY = 500
MAX_CONTAINER_QUERY = 100
MIN_CHARS, MAX_CHARS, DEFAULT_CHARS = 1000, 60000, 20000
#: The largest workbook this server asks Graph to open (bytes).
MAX_WORKBOOK_BYTES = 25 * 1024 * 1024
MAX_SITE_LOOKUPS = MAX_ITEMS
SITE_PAGE = 50
MAX_PAGES = 3

PRODUCT = "SharePoint and OneDrive (Microsoft Graph)"
NAME = "documents-sharepoint"
CAPABILITIES = [
    "search",
    "read",
    "list_containers",
    "filter_by_container",
    "filter_by_modified_after",
    "acts_as_user",
    "read:xlsx",
]
SUPPORTED = "Excel workbooks (.xlsx)"

_TAG = re.compile(r"<[^>]*>")
_BLANK = re.compile(r"\s+")
_SITE_ID = re.compile(r"^[0-9A-Fa-f-]{36}$")
_SEARCH_WORDS = re.compile(r"[^\w\s-]", re.UNICODE)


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
    """Text from Graph, as one line, at most `limit` characters; `None` when there is none."""
    if not isinstance(value, str):
        return None
    text = _BLANK.sub(" ", value).strip()
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


def snippet_of(summary: object) -> str:
    """Graph's hit summary as plain text: its highlight markup (`<c0>`, `<ddd/>`) removed, entities decoded."""
    if not isinstance(summary, str):
        return ""
    text = html.unescape(_TAG.sub(" ", summary))
    return clip(text, SNIPPET_CHARS) or ""


def person_name(resource: dict[str, Any]) -> str | None:
    for key in ("lastModifiedBy", "createdBy"):
        who = resource.get(key)
        user = who.get("user") if isinstance(who, dict) else None
        name = clip(user.get("displayName"), FIELD_CHARS) if isinstance(user, dict) else None
        if name:
            return name
    return None


def mime_of(name: str, file: object) -> str | None:
    declared = file.get("mimeType") if isinstance(file, dict) else None
    if isinstance(declared, str) and 0 < len(declared) <= 120 and declared.isascii():
        return declared
    return mimetypes.guess_type(name)[0]


def moment_of(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def web_url(value: object) -> str | None:
    url = clip(value, URL_CHARS)
    return url if url is not None and url.startswith("https://") and " " not in url else None


def site_path(site_id: str) -> str:
    return f"/sites/{quote(site_id, safe=',')}"


class Tools:
    def __init__(self, graph: Graph) -> None:
        self.graph = graph

    # ---- get_provider ---------------------------------------------------------------------------

    def get_provider(self) -> Provider:
        return Provider(name=NAME, product=PRODUCT, capabilities=list(CAPABILITIES))

    # ---- search_documents -----------------------------------------------------------------------

    async def search_documents(
        self,
        token: str,
        query: str,
        limit: int = 10,
        container: str | None = None,
        modified_after: str | None = None,
    ) -> Found:
        if not 1 <= len(query) <= MAX_QUERY:
            raise invalid(f"query is 1 to {MAX_QUERY} characters")
        if not 1 <= limit <= MAX_ITEMS:
            raise invalid(f"limit is 1 to {MAX_ITEMS}")
        after = kql.parse_moment(modified_after) if modified_after is not None else None
        site_url: str | None = None
        if container is not None:
            site = await self.graph.get(token, site_path(ids.check_site(container)), {"$select": "id,webUrl"})
            site_url = web_url(site.get("webUrl"))
            if site_url is None:
                raise Failure("upstream_error", "Microsoft Graph gave no address for the container")
        query_string = kql.build(query, site_url=site_url, modified_after=after)
        body = {
            "requests": [
                {
                    "entityTypes": ["driveItem"],
                    "query": {"queryString": query_string},
                    "from": 0,
                    "size": limit + 1,
                }
            ]
        }
        answer = await self.graph.post(token, "/search/query", body)
        hits, more = _hits(answer)
        names: dict[str, str | None] = {}
        items: list[Item] = []
        for hit in hits:
            item = await self._item(token, hit, names, after)
            if item is not None:
                items.append(item)
        return Found(items=items[:limit], truncated=len(items) > limit or more)

    async def _item(
        self, token: str, hit: dict[str, Any], names: dict[str, str | None], after: datetime | None
    ) -> Item | None:
        resource = hit.get("resource")
        if not isinstance(resource, dict) or "folder" in resource:
            return None
        parent = resource.get("parentReference")
        drive = parent.get("driveId") if isinstance(parent, dict) else None
        item_id, name, url = (
            resource.get("id"),
            clip(resource.get("name"), FIELD_CHARS),
            web_url(resource.get("webUrl")),
        )
        if not (isinstance(drive, str) and isinstance(item_id, str) and name and url):
            return None
        identifier = ids.encode(drive, item_id)
        if identifier is None:
            return None
        modified = moment_of(resource.get("lastModifiedDateTime"))
        if after is not None and (modified is None or modified <= after):
            return None
        site = parent.get("siteId") if isinstance(parent, dict) else None
        return Item(
            id=identifier,
            title=name,
            url=url,
            container=await self._site_name(token, site, names),
            snippet=snippet_of(hit.get("summary")),
            modified_at=clip(resource.get("lastModifiedDateTime"), 40),
            author=person_name(resource),
            mime=mime_of(name, resource.get("file")),
        )

    async def _site_name(self, token: str, site: object, names: dict[str, str | None]) -> str | None:
        """The display name of a site, asked of Graph once per site per call (never kept between calls)."""
        if not isinstance(site, str) or not (ids.site_ok(site) or _SITE_ID.fullmatch(site)):
            return None
        if site not in names:
            if len(names) >= MAX_SITE_LOOKUPS:
                return None
            try:
                found = await self.graph.get(token, site_path(site), {"$select": "id,displayName"})
                names[site] = clip(found.get("displayName"), FIELD_CHARS)
            except Failure as failure:
                if failure.code not in ("not_found", "forbidden"):
                    raise
                names[site] = None
        return names[site]

    # ---- read_document --------------------------------------------------------------------------

    async def read_document(
        self, token: str, identifier: str, max_chars: int = DEFAULT_CHARS, offset: int = 0
    ) -> Document:
        if not MIN_CHARS <= max_chars <= MAX_CHARS:
            raise invalid(f"max_chars is {MIN_CHARS} to {MAX_CHARS}")
        if offset < 0:
            raise invalid("offset is 0 or more")
        drive, item = ids.decode(identifier)
        path = f"/drives/{quote(drive, safe='')}/items/{quote(item, safe='')}"
        meta = await self.graph.get(token, path, {"$select": "id,name,webUrl,size,lastModifiedDateTime,file,folder"})
        if "folder" in meta:
            raise invalid("that is a folder, not a document")
        name = clip(meta.get("name"), FIELD_CHARS) or "document"
        url = web_url(meta.get("webUrl"))
        if url is None:
            raise Failure("upstream_error", "Microsoft Graph gave no address for the document")
        mime = mime_of(name, meta.get("file"))
        if not (name.lower().endswith(".xlsx") or mime == workbook.XLSX_MIME):
            raise Failure(
                "unsupported_format",
                f"this server reads {SUPPORTED} only; {name!r} is {mime or 'of a type it does not know'}. "
                "Its content is out of reach here: the person can open it at its url",
            )
        size = meta.get("size")
        if isinstance(size, int) and size > MAX_WORKBOOK_BYTES:
            raise Failure("too_large", f"the workbook is {size} bytes; this server opens at most {MAX_WORKBOOK_BYTES}")
        text = await workbook.render(self.graph, token, drive, item)
        page = text[offset : offset + max_chars]
        more = offset + len(page) < len(text)
        return Document(
            id=identifier,
            title=name,
            url=url,
            mime=mime,
            text=page,
            truncated=more,
            next_offset=offset + len(page) if more else None,
            modified_at=clip(meta.get("lastModifiedDateTime"), 40),
        )

    # ---- list_containers ------------------------------------------------------------------------

    async def list_containers(self, token: str, query: str | None = None, limit: int = 20) -> Containers:
        if not 1 <= limit <= MAX_CONTAINERS:
            raise invalid(f"limit is 1 to {MAX_CONTAINERS}")
        if query is not None and not 1 <= len(query) <= MAX_CONTAINER_QUERY:
            raise invalid(f"query is 1 to {MAX_CONTAINER_QUERY} characters")
        # Graph's site search takes words: anything else in what was typed is a separator, never syntax.
        search = " ".join(_SEARCH_WORDS.sub(" ", query).split()) if query is not None else "*"
        if not search:
            raise invalid("the query holds no word to look for")
        found: list[Container] = []
        seen: set[str] = set()
        async for page in self.graph.pages(
            token,
            "/sites",
            {"search": search, "$select": "id,displayName,name,webUrl", "$top": str(SITE_PAGE)},
            max_pages=MAX_PAGES,
        ):
            for site in page:
                identifier, url = site.get("id"), web_url(site.get("webUrl"))
                name = clip(site.get("displayName"), FIELD_CHARS) or clip(site.get("name"), FIELD_CHARS)
                if isinstance(identifier, str) and ids.site_ok(identifier) and name and url and identifier not in seen:
                    seen.add(identifier)
                    found.append(Container(id=identifier, name=name, url=url))
            if len(found) >= limit:
                break
        return Containers(items=found[:limit])


def _hits(answer: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """The hits of a search response, and whether Graph says more exist. Anything else is no hit."""
    values = answer.get("value")
    first = values[0] if isinstance(values, list) and values and isinstance(values[0], dict) else {}
    containers = first.get("hitsContainers")
    container = containers[0] if isinstance(containers, list) and containers and isinstance(containers[0], dict) else {}
    hits = container.get("hits")
    return (
        [h for h in hits if isinstance(h, dict)] if isinstance(hits, list) else [],
        container.get("moreResultsAvailable") is True,
    )
