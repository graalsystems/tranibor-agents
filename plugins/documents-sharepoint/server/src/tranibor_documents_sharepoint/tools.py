# SPDX-License-Identifier: Apache-2.0
"""The profile's four tools (`documents/documents@1`), over Graph with the person's token.

What makes it permission-exact: every call is made with the token of the person it is for, and Graph's own
security trimming decides what comes back; the server holds no index, no cache and no copy, so there is nothing
that could answer for someone else or outlive a right withdrawn. It adds only limits:

- at most `MAX_ITEMS` (20) hits, snippets of at most `SNIPPET_CHARS` (300) characters of plain text (Graph's
  highlight markup removed), titles and names clipped, a document's text at most `max_chars` at a time;
- the agent's words are quoted one by one into the KQL query (`kql.py`), the restrictions are built by the server;
- an id is decoded and checked before it reaches a URL (`ids.py`).

Reading a document's text has two paths. An Excel workbook (`.xlsx`) is read through Graph's workbook API, on
Graph itself (`workbook.py`). Word, PowerPoint, PDF (its text layer), text, Markdown, CSV and HTML are downloaded
and converted in this process (`convert.py`), which needs the tenant's SharePoint and OneDrive hosts to be set on
the connector (the download is a redirect to them, `graph.py`); without them those files answer
`unsupported_format` and say which setting to fill. Any other file, the legacy binary formats (`.doc`, `.xls`,
`.ppt`) included, answers `unsupported_format` too.
"""

from __future__ import annotations

import asyncio
import html
import mimetypes
import re
from datetime import datetime
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel

from . import convert, ids, kql, workbook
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
#: The largest file this server reads (bytes): a workbook it asks Graph to open, a file it downloads.
MAX_FILE_BYTES = 25 * 1024 * 1024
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
#: What a connector with a SharePoint or OneDrive host set reads besides workbooks.
DOWNLOADED = [f"read:{extension}" for extension in convert.EXTENSIONS]
SUPPORTED = "Excel workbooks (.xlsx)"
SUPPORTED_DOWNLOADED = (
    "Excel workbooks (.xlsx), Word (.docx), PowerPoint (.pptx), PDF with a text layer, "
    "and .txt, .md, .csv and .html files"
)
NO_HOST = (
    "this connector reads Excel workbooks (.xlsx) only until an administrator sets the SharePoint or OneDrive host "
    "of the tenant (the connector's `sharepoint_url` and `onedrive_url`, for example https://contoso.sharepoint.com "
    "and https://contoso-my.sharepoint.com), which is where Microsoft Graph serves a file's content from"
)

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
        reads = DOWNLOADED if self.graph.download_hosts else []
        return Provider(name=NAME, product=PRODUCT, capabilities=[*CAPABILITIES, *reads])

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
        size = meta.get("size")
        if name.lower().endswith(".xlsx") or mime == workbook.XLSX_MIME:
            if isinstance(size, int) and size > MAX_FILE_BYTES:
                raise Failure("too_large", f"the workbook is {size} bytes; this server opens at most {MAX_FILE_BYTES}")
            text = await workbook.render(self.graph, token, drive, item)
        else:
            text = await self._converted(token, path, name, mime, url, size)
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

    async def _converted(self, token: str, path: str, name: str, mime: str | None, url: str, size: object) -> str:
        """The text of a file this server downloads and converts; a typed failure for one it cannot."""
        extension = convert.extension_of(name, mime)
        if extension is None:
            raise Failure(
                "unsupported_format",
                f"this server reads {SUPPORTED_DOWNLOADED if self.graph.download_hosts else SUPPORTED} only; "
                f"{name!r} is {mime or 'of a type it does not know'} (a legacy binary format such as .doc, .xls "
                "or .ppt is never read). Its content is out of reach here: the person can open it at its url",
            )
        if not self.graph.download_hosts:
            raise Failure("unsupported_format", f"{name!r} is not read: {NO_HOST}. The person can open it at its url")
        if isinstance(size, int) and size > MAX_FILE_BYTES:
            raise Failure("too_large", f"the file is {size} bytes; this server reads at most {MAX_FILE_BYTES}")
        data = await self.graph.download(token, f"{path}/content", MAX_FILE_BYTES)
        try:
            return await asyncio.to_thread(convert.to_markdown, extension, data)
        except convert.NoText:
            raise Failure(
                "no_text_layer",
                f"{name!r} is a PDF with no text layer (a scan, or images only) and this server does no OCR: "
                f"the person can open it at {url}",
            ) from None
        except convert.Protected:
            raise Failure(
                "unsupported_format", f"{name!r} is protected by a password: the person can open it at {url}"
            ) from None
        except convert.TooBig as big:
            raise Failure("too_large", f"{name!r} is too large to convert here ({big})") from None
        except convert.Unreadable as unreadable:
            raise Failure(
                "unsupported_format",
                f"{name!r} could not be read as a .{extension} file ({unreadable}): it may be corrupt, or not what "
                f"its name says. The person can open it at {url}",
            ) from None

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
