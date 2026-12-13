# SPDX-License-Identifier: Apache-2.0
"""A seeded in-memory Microsoft Graph, served as an `httpx` transport (`DOCUMENTS_SHAREPOINT_FAKE=1`).

It answers the reads the server makes (`POST /search/query`, `/sites`, `/sites/{id}`, `/drives/{d}/items/{i}` and
the workbook API under it) for a small tenant, `example.test`, and it does what Graph does that matters here:
**a person only ever sees what their rights allow**, in a search, a lookup and a read alike (a document they may
not see is a 404, as in Graph, never a 403 that would confirm it exists).

- Three people. `camille.martin@example.test` (the default: any token that is not special is hers),
  `alex.durand@example.test` and `sam.petit@example.test`, who are members of different sites and, within a site,
  may see different files.
- Two sites. `Team` (all three) and `Projects` (Camille and Alex), with a file each of them alone may see.
- Files: Excel workbooks (their content is served through the workbook API); a legacy Word document (`.doc`, a
  format this server never reads); a workbook over the size cap; and four text files (`.txt`, `.md`, `.csv`, `.html`)
  whose content is downloaded: Graph's `/content` answers a 302 to a pre-authenticated address on the tenant's
  own host (`example.sharepoint.test`, or `example-my.sharepoint.test` for OneDrive), as the real one does. A test
  adds the Word, PowerPoint and PDF files it needs (`FakeFile(content=...)`): they are built with writers that are
  not a dependency of the server.

Tokens it treats specially: `fake-expired` is refused (401), `fake-forbidden` (403, a tenant that did not consent
to the permissions), `fake-throttled` (429, Retry-After 7); `fake:<address>` is that person, and sees nothing at
all when the address is not one of the three.

A request to a download host is recorded in `downloads` (host, path and query, headers) and is refused (400) when
it carries an `Authorization` header: a pre-authenticated address needs none, and a bearer sent there is the
mistake the server must never make. A `FakeFile` may name another `redirect_host` (a host the connector does not
list), or redirect a second time (`second_redirect`).

The query string of a search must have exactly the shape the server builds (quoted words, an optional
`path:"<site url>"` and an optional `LastModifiedTime>=<day>`, joined by `AND`): anything else is a 400, so a test
that sends a query the server should have refused or quoted finds out. Every request is recorded in `calls`,
its bearer token in `tokens`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote

import httpx

from .config import FAKE_DOWNLOAD_HOSTS
from .workbook import XLSX_MIME, column_letters, parse_address

HOST = "example.sharepoint.test"
ONEDRIVE_HOST = "example-my.sharepoint.test"
GRAPH_HOST = "graph.microsoft.com"
assert frozenset({HOST, ONEDRIVE_HOST}) == FAKE_DOWNLOAD_HOSTS
DOMAIN = "example.test"
CAMILLE = f"camille.martin@{DOMAIN}"
ALEX = f"alex.durand@{DOMAIN}"
SAM = f"sam.petit@{DOMAIN}"
NAMES = {CAMILLE: "Camille Martin", ALEX: "Alex Durand", SAM: "Sam Petit"}
EXPIRED = "fake-expired"
FORBIDDEN = "fake-forbidden"
THROTTLED = "fake-throttled"
DOC_MIME = "application/msword"

TEAM = f"{HOST},0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0,1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
PROJECTS = f"{HOST},9f8e7d6c-5b4a-4938-8271-605f4e3d2c1b,2b3c4d5e-6f7a-4b8c-9d0e-1f2a3b4c5d6e"
TEAM_DRIVE = "b!TeamLibrary-0123456789abcdefghij"
PROJECTS_DRIVE = "b!ProjectsLibrary-0123456789abcdefg"
MEMBERS = {TEAM: {CAMILLE, ALEX, SAM}, PROJECTS: {CAMILLE, ALEX}}
SITE_NAMES = {TEAM: "Team", PROJECTS: "Projects"}
SITE_URLS = {TEAM: f"https://{HOST}/sites/team", PROJECTS: f"https://{HOST}/sites/projects"}
DRIVES = {TEAM: TEAM_DRIVE, PROJECTS: PROJECTS_DRIVE}

#: What the server's query looks like once built: a group of quoted words, then the optional restrictions.
_QUERY = re.compile(
    r'^\((?P<words>(?:"[^"]+"(?: |(?=\))))+)\)'
    r'(?: AND path:"(?P<path>https://[^"\s]+)")?'
    r"(?: AND LastModifiedTime>=(?P<day>\d{4}-\d\d-\d\d))?$"
)
_WORD = re.compile(r'"([^"]+)"')
_RANGE = re.compile(r"^range\(address='([A-Z]{1,3}[0-9]{1,7}(?::[A-Z]{1,3}[0-9]{1,7})?)'\)$")


@dataclass
class FakeFile:
    key: str
    site: str
    name: str
    viewers: frozenset[str]
    modified: str
    author: str = CAMILLE
    mime: str = XLSX_MIME
    size: int = 20_000
    #: sheet name -> rows; `None` for a file that is not a workbook.
    sheets: dict[str, list[list[Any]]] | None = None
    hidden_sheets: tuple[str, ...] = ()
    extra_text: str = ""
    #: The bytes `/content` leads to, for a file that is downloaded rather than read through the workbook API.
    content: bytes | None = None
    #: Where `/content` redirects to; the SharePoint host by default.
    redirect_host: str | None = None
    #: The download address itself redirects once more (a server must follow no second hop).
    second_redirect: bool = False

    @property
    def drive(self) -> str:
        return DRIVES[self.site]

    @property
    def item(self) -> str:
        return f"01{self.key.upper().replace('-', '')}FAKEITEM"

    @property
    def url(self) -> str:
        return f"{SITE_URLS[self.site]}/Shared%20Documents/{quote(self.name)}"

    def text(self) -> str:
        cells = [str(c) for rows in (self.sheets or {}).values() for row in rows for c in row if c is not None]
        return " ".join([self.name, self.extra_text, *cells]).lower()


def _rows(prefix: str, count: int, width: int = 3) -> list[list[Any]]:
    head: list[Any] = [f"Column {c}" for c in range(1, width + 1)]
    return [head, *([i, *[f"{prefix} {i} {c}" for c in range(width - 1)]] for i in range(1, count))]


def seed() -> list[FakeFile]:
    everyone = frozenset({CAMILLE, ALEX, SAM})
    two = frozenset({CAMILLE, ALEX})
    return [
        FakeFile(
            "roadmap",
            TEAM,
            "Lighthouse roadmap.xlsx",
            everyone,
            "2026-11-02T09:15:00Z",
            sheets={
                "Roadmap": [
                    ["Quarter", "Goal", "Owner"],
                    ["Q1", "Ship the lighthouse pilot", "Camille"],
                    ["Q2", "Lighthouse rollout to every site", "Alex"],
                ],
                "Scratch": [["never shown"]],
            },
            hidden_sheets=("Scratch",),
        ),
        FakeFile(
            "budget",
            PROJECTS,
            "Lighthouse budget.xlsx",
            two,
            "2026-10-12T14:00:00Z",
            author=ALEX,
            sheets={"Budget": [["Item", "Amount"], ["Lighthouse pilot", 12000.0], ["Training", 3500.5]]},
        ),
        FakeFile(
            "tangerine",
            PROJECTS,
            "Tangerine notes.xlsx",
            frozenset({CAMILLE}),
            "2026-11-20T08:30:00Z",
            sheets={"Notes": [["Topic", "Note"], ["Tangerine", "Only Camille may read this."]]},
        ),
        FakeFile(
            "graphite",
            PROJECTS,
            "Graphite one-to-ones.xlsx",
            frozenset({ALEX}),
            "2026-11-21T16:45:00Z",
            author=ALEX,
            sheets={"Notes": [["Topic", "Note"], ["Graphite", "Only Alex may read this."]]},
        ),
        FakeFile(
            "marathon",
            TEAM,
            "Marathon log.xlsx",
            everyone,
            "2026-09-30T18:00:00Z",
            sheets={
                "Training": [["Day", "Session"]]
                + [[d, f"Run of {10 + d % 7} km along the river with the whole team, day {d}"] for d in range(1, 121)]
            },
        ),
        FakeFile(
            "sandstone",
            TEAM,
            "Sandstone offer.doc",
            everyone,
            "2026-08-05T11:20:00Z",
            mime=DOC_MIME,
            extra_text="the sandstone offer letter, a legacy word document",
            size=48_000,
        ),
        FakeFile(
            "minutes",
            TEAM,
            "Meeting minutes.txt",
            everyone,
            "2026-03-10T09:00:00Z",
            mime="text/plain",
            extra_text="the weekly meeting minutes: peppermint was agreed",
            content=b"Weekly meeting minutes\n\nDecision: peppermint is the codename.\nOwner: Camille.\n",
        ),
        FakeFile(
            "handbook",
            TEAM,
            "Team handbook.md",
            everyone,
            "2026-03-11T09:00:00Z",
            mime="text/markdown",
            extra_text="the team handbook: how we work, with a rhubarb policy",
            content=b"# Team handbook\n\n## How we work\n\nWe keep a **rhubarb** policy.\n\n- one\n- two\n",
        ),
        FakeFile(
            "contacts",
            TEAM,
            "Contacts.csv",
            everyone,
            "2026-03-12T09:00:00Z",
            mime="text/csv",
            extra_text="the contacts list: saffron supplier",
            content=b"Name,Role,City\nCamille,Lead,Lyon\nAlex,Saffron supplier,Paris\n",
        ),
        FakeFile(
            "intranet",
            TEAM,
            "Intranet page.html",
            everyone,
            "2026-03-13T09:00:00Z",
            mime="text/html",
            extra_text="the intranet page about juniper",
            content=(
                b"<html><head><title>x</title><script>alert(1)</script></head><body><h1>Intranet</h1>"
                b"<p>About <b>juniper</b> and <a href='https://example.test/x'>a link</a>.</p></body></html>"
            ),
        ),
        FakeFile(
            "obsidian",
            TEAM,
            "Obsidian archive.xlsx",
            everyone,
            "2026-07-01T07:00:00Z",
            size=30 * 1024 * 1024,
            sheets={"Archive": [["Year", "Box"], [2019, "obsidian box"]]},
        ),
        FakeFile(
            "quirks",
            TEAM,
            "Quirks.xlsx",
            everyone,
            "2026-06-01T10:00:00Z",
            sheets={
                "Odd": [
                    ["Text", "Number", "Flag", "Empty"],
                    ["a|b", 3.0, True, None],
                    ["line one\nline two", 2.5, False, ""],
                    ["quirks " + "x" * 300, 0, True, None],
                ]
            },
        ),
        FakeFile(
            "ledger",
            TEAM,
            "Wide ledger.xlsx",
            everyone,
            "2026-05-01T10:00:00Z",
            sheets={
                "Ledger": [[f"c{c}" for c in range(1, 41)]]
                + [[r, *[f"ledger{r}x{c}" for c in range(1, 40)]] for r in range(1, 600)]
            },
        ),
        FakeFile(
            "sheafs",
            TEAM,
            "Many sheets.xlsx",
            everyone,
            "2026-04-01T10:00:00Z",
            sheets={f"S{n}": [["sheafs", n]] for n in range(1, 26)},
        ),
    ]


@dataclass
class FakeGraph:
    """The transport: `httpx.MockTransport(FakeGraph())`."""

    files: list[FakeFile] = field(default_factory=seed)
    calls: list[tuple[str, str, Any]] = field(default_factory=list)
    #: The bearer token of each request, in order: what Graph is sent, which is the person's and nothing else.
    tokens: list[str] = field(default_factory=list)
    #: Each request to a download host: `(host, path and query, lower-case headers)`.
    downloads: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    #: The pre-authenticated addresses handed out: their `tempauth` value to the file.
    grants: dict[str, FakeFile] = field(default_factory=dict)

    # ---- plumbing -------------------------------------------------------------------------------

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != GRAPH_HOST:
            return self.download(request)
        body = json.loads(request.content) if request.content else None
        self.calls.append(
            (request.method, request.url.path + ("?" + request.url.query.decode() if request.url.query else ""), body)
        )
        auth = request.headers.get("authorization", "")
        token = auth.removeprefix("Bearer ").strip()
        self.tokens.append(token)
        if not auth.startswith("Bearer ") or token == EXPIRED:
            return _error(401, "InvalidAuthenticationToken")
        if token == FORBIDDEN:
            return _error(403, "accessDenied")
        if token == THROTTLED:
            return _error(429, "activityLimitReached", {"Retry-After": "7"})
        who = token.removeprefix("fake:").lower() if token.startswith("fake:") else CAMILLE
        path = unquote(request.url.path).removeprefix("/v1.0")
        if request.method == "POST" and path == "/search/query":
            return self.search(who, body)
        if request.method == "GET" and path == "/sites":
            return self.sites(who, dict(request.url.params))
        if request.method == "GET" and (m := re.fullmatch(r"/sites/([^/]+)", path)):
            return self.site(who, m.group(1))
        if request.method == "GET" and (
            m := re.fullmatch(r"/drives/([^/]+)/items/([^/]+)(/workbook/.*|/content)?", path)
        ):
            return self.item(who, m.group(1), m.group(2), m.group(3))
        return _error(404, "itemNotFound")

    def sees(self, who: str, doc: FakeFile) -> bool:
        return who in doc.viewers and who in MEMBERS[doc.site]

    # ---- search ---------------------------------------------------------------------------------

    def search(self, who: str, body: Any) -> httpx.Response:
        request = body["requests"][0] if isinstance(body, dict) and body.get("requests") else {}
        if request.get("entityTypes") != ["driveItem"]:
            return _error(400, "invalidRequest")
        query = _QUERY.match(str(request.get("query", {}).get("queryString", "")))
        if query is None:
            return _error(400, "invalidRequest")
        words = [w.lower() for w in _WORD.findall(query["words"])]
        found = [
            d
            for d in self.files
            if self.sees(who, d)
            and all(w in d.text() for w in words)
            and (query["path"] is None or SITE_URLS[d.site] == query["path"])
            and (query["day"] is None or d.modified[:10] >= query["day"])
        ]
        start, size = int(request.get("from", 0)), int(request.get("size", 25))
        page = found[start : start + size]
        hits = [self.hit(d, words, rank) for rank, d in enumerate(page, 1)]
        container = {"hits": hits, "total": len(found), "moreResultsAvailable": start + size < len(found)}
        return httpx.Response(200, json={"value": [{"searchTerms": words, "hitsContainers": [container]}]})

    def hit(self, doc: FakeFile, words: list[str], rank: int) -> dict[str, Any]:
        text = doc.text()
        at = max(text.find(words[0]), 0)
        around = text[max(at - 40, 0) : at + 120]
        summary = around.replace(words[0], f"<c0>{words[0]}</c0>") + "<ddd/>"
        who = {"user": {"displayName": NAMES[doc.author], "email": doc.author}}
        return {
            "hitId": doc.item,
            "rank": rank,
            "summary": summary,
            "resource": {
                "@odata.type": "#microsoft.graph.driveItem",
                "id": doc.item,
                "name": doc.name,
                "webUrl": doc.url,
                "size": doc.size,
                "lastModifiedDateTime": doc.modified,
                "createdBy": who,
                "lastModifiedBy": who,
                "file": {"mimeType": doc.mime},
                "parentReference": {"driveId": doc.drive, "siteId": doc.site},
            },
        }

    # ---- sites ----------------------------------------------------------------------------------

    def sites(self, who: str, params: dict[str, str]) -> httpx.Response:
        words = params.get("search", "*").lower().split()
        found = [
            {"id": s, "displayName": n, "name": n.lower(), "webUrl": SITE_URLS[s]}
            for s, n in SITE_NAMES.items()
            if who in MEMBERS[s] and (words == ["*"] or all(w in n.lower() for w in words))
        ]
        return httpx.Response(200, json={"value": found})

    def site(self, who: str, site: str) -> httpx.Response:
        if site not in SITE_NAMES or who not in MEMBERS[site]:
            return _error(404, "itemNotFound")
        return httpx.Response(200, json={"id": site, "displayName": SITE_NAMES[site], "webUrl": SITE_URLS[site]})

    # ---- items and the workbook API -------------------------------------------------------------

    def item(self, who: str, drive: str, item: str, workbook: str | None) -> httpx.Response:
        doc = next((d for d in self.files if d.drive == drive and d.item == item), None)
        if doc is None or not self.sees(who, doc):
            return _error(404, "itemNotFound")
        if workbook == "/content":
            return self.content(doc)
        if workbook is None:
            return httpx.Response(
                200,
                json={
                    "id": doc.item,
                    "name": doc.name,
                    "webUrl": doc.url,
                    "size": doc.size,
                    "lastModifiedDateTime": doc.modified,
                    "file": {"mimeType": doc.mime},
                },
            )
        if doc.sheets is None:
            return _error(400, "invalidRequest")
        return self.workbook(doc, workbook.removeprefix("/workbook/"))

    def content(self, doc: FakeFile) -> httpx.Response:
        """What Graph does: a 302 to a pre-authenticated address on the tenant's own host (no body)."""
        if doc.content is None:
            return _error(404, "itemNotFound")
        grant = f"fake-preauth-{len(self.grants) + 1}-{doc.key}"
        self.grants[grant] = doc
        host = doc.redirect_host or HOST
        location = f"https://{host}/sites/x/_layouts/15/download.aspx?UniqueId={doc.item}&tempauth={grant}"
        return httpx.Response(302, headers={"Location": location})

    def download(self, request: httpx.Request) -> httpx.Response:
        """A tenant's own host: it needs no token, and a bearer sent to it is refused."""
        headers = {k.lower(): v for k, v in request.headers.items()}
        self.downloads.append((request.url.host, request.url.path + "?" + request.url.query.decode(), headers))
        if "authorization" in headers:
            return httpx.Response(400, text="a pre-authenticated address takes no Authorization header")
        doc = self.grants.get(request.url.params.get("tempauth", ""))
        if doc is None or request.url.params.get("UniqueId") != doc.item:
            return httpx.Response(403, text="the address is not valid")
        if doc.second_redirect:
            return httpx.Response(
                302, headers={"Location": f"https://{HOST}/again?tempauth={request.url.params['tempauth']}"}
            )
        assert doc.content is not None
        return httpx.Response(200, content=doc.content, headers={"Content-Type": doc.mime})

    def workbook(self, doc: FakeFile, path: str) -> httpx.Response:
        assert doc.sheets is not None
        ids = {f"{{00000000-0001-0000-{n:04d}-000000000000}}": name for n, name in enumerate(doc.sheets)}
        if path == "worksheets":
            sheets = [
                {"id": i, "name": n, "visibility": "Hidden" if n in doc.hidden_sheets else "Visible"}
                for i, n in ids.items()
            ]
            return httpx.Response(200, json={"value": sheets})
        match = re.fullmatch(r"worksheets/([^/]+)/(.+)", path)
        if match is None or match.group(1) not in ids:
            return _error(404, "itemNotFound")
        rows = doc.sheets[ids[match.group(1)]]
        width, quoted = (
            max(len(r) for r in rows),
            f"'{ids[match.group(1)]}'" if " " in ids[match.group(1)] else ids[match.group(1)],
        )
        if match.group(2) == "usedRange(valuesOnly=true)":
            last = f"{column_letters(width)}{len(rows)}"
            return httpx.Response(
                200, json={"address": f"{quoted}!A1:{last}", "rowCount": len(rows), "columnCount": width}
            )
        wanted = _RANGE.match(match.group(2))
        parsed = parse_address(f"{quoted}!{wanted.group(1)}") if wanted else None
        if parsed is None:
            return _error(400, "invalidRequest")
        c1, r1, c2, r2 = parsed
        grid = [
            [(rows[r - 1][c - 1] if r <= len(rows) and c <= len(rows[r - 1]) else None) for c in range(c1, c2 + 1)]
            for r in range(r1, r2 + 1)
        ]
        grid = [[("" if v is None else v) for v in row] for row in grid]
        return httpx.Response(200, json={"address": f"{quoted}!{wanted.group(1) if wanted else ''}", "values": grid})


def _error(status: int, code: str, headers: dict[str, str] | None = None) -> httpx.Response:
    message = "A message that quotes data and must never be echoed: Tangerine notes"
    return httpx.Response(status, json={"error": {"code": code, "message": message}}, headers=headers)
