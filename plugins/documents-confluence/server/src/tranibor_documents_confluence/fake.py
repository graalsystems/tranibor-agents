# SPDX-License-Identifier: Apache-2.0
"""A seeded in-memory Confluence Cloud site, served as an `httpx` transport (`DOCUMENTS_CONFLUENCE_FAKE=1`).

It answers the reads the server makes (`GET /wiki/rest/api/search` by CQL, `/wiki/api/v2/pages/{id}`,
`/wiki/api/v2/blogposts/{id}` and `/wiki/api/v2/spaces`) for a small site, `example.atlassian.net`, and it does what
Confluence does that matters here: **a person only ever sees what their own permissions allow**, in a search, a lookup
and a read alike (a page they may not see is a 404, never a 403 that would confirm it exists), and the person is
whoever the request's HTTP Basic credentials say: the email and API token of an account of the site.

- Three people, each with an API token. `camille.martin@example.test` (token `camille-token`),
  `alex.durand@example.test` (`alex-token`) and `sam.petit@example.test` (`sam-token`), who are members of different
  spaces and, within a space, may see different pages (a page restriction).
- Three spaces. `ENG` (all three), `HR` (Camille and Alex) and Camille's personal space, with a page each of them
  alone may see, and a blog post.
- Special credentials: a known email with a token that is not its own, or none, is 401; `forbidden@example.test` is a
  deactivated account (403); `throttled@example.test` is answered 429 (`Retry-After: 1`) once, then as Camille;
  `throttled-always@example.test` is answered 429 every time.

The CQL of a search must have exactly the shape the server builds (`type in (...)`, `text ~ "<word>"` terms, an
optional `space = "<key>"` and an optional `lastmodified >= "<day>"`, joined by `AND`): anything else is a 400, so a
test that sends a query the server should have refused or quoted finds out. Every request is recorded in `calls`,
its `Authorization` header in `authorizations`.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from html import unescape
from typing import Any
from urllib.parse import unquote

import httpx

from .config import FAKE_BASE_URL

HOST = "example.atlassian.net"
BASE = FAKE_BASE_URL
DOMAIN = "example.test"
CAMILLE = f"camille.martin@{DOMAIN}"
ALEX = f"alex.durand@{DOMAIN}"
SAM = f"sam.petit@{DOMAIN}"
DEACTIVATED = f"forbidden@{DOMAIN}"
THROTTLED = f"throttled@{DOMAIN}"
THROTTLED_ALWAYS = f"throttled-always@{DOMAIN}"
TOKENS = {
    CAMILLE: "camille-token",
    ALEX: "alex-token",
    SAM: "sam-token",
    DEACTIVATED: "deactivated-token",
    THROTTLED: "throttled-token",
    THROTTLED_ALWAYS: "throttled-always-token",
}
NAMES = {CAMILLE: "Camille Martin", ALEX: "Alex Durand", SAM: "Sam Petit"}
#: A credential as the platform's headers carry it, and as a test gives it: `<email>:<token>`.
PERSON = f"{CAMILLE}:{TOKENS[CAMILLE]}"
ALEX_PERSON = f"{ALEX}:{TOKENS[ALEX]}"
SAM_PERSON = f"{SAM}:{TOKENS[SAM]}"
EXPIRED = f"{CAMILLE}:revoked-token"

ENG, HR, PERSONAL = "ENG", "HR", "~5b10ac8d82e05b22cc7d4ef5"
SPACE_NAMES = {ENG: "Engineering", HR: "People & Culture", PERSONAL: "Camille Martin"}
SPACE_IDS = {ENG: "1001", HR: "1002", PERSONAL: "1003"}
MEMBERS = {ENG: {CAMILLE, ALEX, SAM}, HR: {CAMILLE, ALEX}, PERSONAL: {CAMILLE}}

_TYPES = "(?:page|blogpost|attachment)"
_QUERY = re.compile(
    rf"^type in \((?P<types>{_TYPES}(?:, {_TYPES})*)\)"
    r'(?P<terms>(?: AND text ~ "[^"\\\x00-\x1f]+")+)'
    r'(?: AND space = "(?P<space>[^"\\\x00-\x1f]+)")?'
    r'(?: AND lastmodified >= "(?P<day>\d{4}-\d\d-\d\d)")?$'
)
_TERM = re.compile(r'text ~ "([^"]+)"')
_TAG = re.compile(r"<[^>]+>")


@dataclass
class FakePage:
    key: str
    space: str
    title: str
    html: str
    modified: str
    author: str = CAMILLE
    kind: str = "page"
    status: str = "current"
    #: Who may see it besides the space's permissions (a page restriction); `None`: every member of the space.
    viewers: frozenset[str] | None = None
    #: The stored form, when a test wants the server to read it (`body-format=storage`).
    storage: str | None = None
    #: Whether the site gives an `export_view` body.
    rendered: bool = True

    @property
    def id(self) -> str:
        return str(10_000 + sum(ord(c) * (n + 1) for n, c in enumerate(self.key)))

    @property
    def path(self) -> str:
        section = "pages" if self.kind == "page" else "blog"
        return f"/spaces/{self.space}/{section}/{self.id}/{self.title.replace(' ', '+')}"

    def text(self) -> str:
        return " ".join([self.title, unescape(_TAG.sub(" ", self.html))]).lower()


def seed() -> list[FakePage]:
    runbook = (
        "<h1>Runbook</h1><p>Restart the <strong>quartz</strong> service, then check "
        '<a href="/wiki/spaces/ENG/pages/555/Dashboards">the dashboards</a> or '
        '<a href="https://status.example.test/x">the status page</a> <a href="javascript:alert(1)">bad</a>.</p>'
        "<ul><li>drain the node</li><li>restart<ul><li>wait for green</li></ul></li></ul>"
        "<ol><li>page the owner</li></ol>"
        '<table class="confluenceTable"><tbody><tr><th>Check</th><th>Expect</th></tr>'
        "<tr><td>health | probe</td><td><p>ok</p><p>fast</p></td></tr></tbody></table>"
        '<div class="code panel pdl"><div class="codeContent panelContent pdl"><pre class="syntaxhighlighter-pre">'
        "systemctl restart quartz</pre></div></div>"
        '<img src="/wiki/download/x.png" alt="architecture diagram"><script>steal()</script>'
    )
    marathon = "".join(
        f"<p>Run {n} of the marathon plan: easy kilometres along the river with the whole team on day {n}.</p>"
        for n in range(1, 71)
    )
    return [
        FakePage(
            "roadmap",
            ENG,
            "Lighthouse roadmap",
            "<h2>Goals</h2><p>Ship the lighthouse pilot in Q1, then roll lighthouse out to every team.</p>",
            "2026-11-02T09:15:00.000Z",
        ),
        FakePage(
            "budget",
            HR,
            "Lighthouse budget",
            "<p>The lighthouse pilot costs 12000 euros; training is 3500.</p>",
            "2026-10-12T14:00:00.000Z",
            author=ALEX,
        ),
        FakePage(
            "tangerine",
            HR,
            "Tangerine notes",
            "<p>Tangerine: only Camille may read this page.</p>",
            "2026-11-20T08:30:00.000Z",
            viewers=frozenset({CAMILLE}),
        ),
        FakePage(
            "graphite",
            HR,
            "Graphite one-to-ones",
            "<p>Graphite: only Alex may read this page.</p>",
            "2026-11-21T16:45:00.000Z",
            author=ALEX,
            viewers=frozenset({ALEX}),
        ),
        FakePage("marathon", ENG, "Marathon log", marathon, "2026-09-30T18:00:00.000Z"),
        FakePage("runbook", ENG, "Service runbook", runbook, "2026-08-01T10:00:00.000Z"),
        FakePage(
            "release",
            ENG,
            "Release notes",
            "<p>The quince release is out: <em>faster</em> search.</p>",
            "2026-07-01T07:00:00.000Z",
            kind="blogpost",
        ),
        FakePage(
            "diary",
            PERSONAL,
            "Camille's diary",
            "<p>My persimmon diary, for my eyes only.</p>",
            "2026-06-01T10:00:00.000Z",
        ),
        FakePage(
            "trash",
            ENG,
            "Old plan",
            "<p>The obsolete plan, in the trash.</p>",
            "2026-05-01T10:00:00.000Z",
            status="trashed",
        ),
    ]


@dataclass
class FakeConfluence:
    """The transport: `httpx.MockTransport(FakeConfluence())`."""

    pages: list[FakePage] = field(default_factory=seed)
    calls: list[tuple[str, str]] = field(default_factory=list)
    #: The `Authorization` header of each request, in order: what Confluence is sent.
    authorizations: list[str] = field(default_factory=list)
    throttled: int = 0

    # ---- plumbing -------------------------------------------------------------------------------

    def __call__(self, request: httpx.Request) -> httpx.Response:
        query = "?" + request.url.query.decode() if request.url.query else ""
        self.calls.append((request.method, request.url.path + query))
        auth = request.headers.get("authorization", "")
        self.authorizations.append(auth)
        if request.url.host != HOST or request.method != "GET":
            return _error(404, "NOT_FOUND")
        who = self.account(auth)
        if who is None:
            return _error(401, "UNAUTHORIZED")
        if who == DEACTIVATED:
            return _error(403, "FORBIDDEN")
        if who == THROTTLED_ALWAYS or (who == THROTTLED and not self.throttled):
            self.throttled += 1
            return _error(429, "RATE_LIMITED", {"Retry-After": "1"})
        who = CAMILLE if who in (THROTTLED, THROTTLED_ALWAYS) else who
        path, params = unquote(request.url.path), dict(request.url.params)
        if path == "/wiki/rest/api/search":
            return self.search(who, params)
        if path == "/wiki/api/v2/spaces":
            return self.spaces(who, params)
        if m := re.fullmatch(r"/wiki/api/v2/(pages|blogposts)/([^/]+)", path):
            return self.content(who, "page" if m.group(1) == "pages" else "blogpost", m.group(2), params)
        return _error(404, "NOT_FOUND")

    @staticmethod
    def account(auth: str) -> str | None:
        """The email of the account the Basic credentials belong to, `None` when they are not an account's."""
        if not auth.startswith("Basic "):
            return None
        try:
            email, _, token = base64.b64decode(auth.removeprefix("Basic ")).decode().partition(":")
        except ValueError:
            return None
        return email if TOKENS.get(email) == token and token else None

    def sees(self, who: str, page: FakePage) -> bool:
        return who in MEMBERS[page.space] and (page.viewers is None or who in page.viewers)

    # ---- search ---------------------------------------------------------------------------------

    def search(self, who: str, params: dict[str, str]) -> httpx.Response:
        query = _QUERY.match(params.get("cql", ""))
        if query is None:
            return _error(400, "BAD_REQUEST")
        types = query["types"].split(", ")
        words = [w.lower() for w in _TERM.findall(query["terms"])]
        found = [
            p
            for p in self.pages
            if p.status == "current"
            and p.kind in types
            and self.sees(who, p)
            and all(w in p.text() for w in words)
            and (query["space"] is None or p.space == query["space"])
            and (query["day"] is None or p.modified[:10] >= query["day"])
        ]
        start, size = int(params.get("start", 0)), int(params.get("limit", 25))
        results = [self.hit(p, words) for p in found[start : start + size]]
        links: dict[str, str] = {"base": BASE, "context": "/wiki"}
        if start + size < len(found):
            links["next"] = f"/rest/api/search?start={start + size}&limit={size}"
        body = {"results": results, "start": start, "limit": size, "size": len(results), "totalSize": len(found)}
        return httpx.Response(200, json={**body, "_links": links})

    def hit(self, page: FakePage, words: list[str]) -> dict[str, Any]:
        text = unescape(_TAG.sub(" ", page.html))
        at = max(text.lower().find(words[0]), 0)
        around = " ".join(text[max(at - 40, 0) : at + 160].split())
        marked = re.sub(f"(?i)({re.escape(words[0])})", r"@@@hl@@@\1@@@endhl@@@", around)
        return {
            "content": {
                "id": page.id,
                "type": page.kind,
                "status": "current",
                "title": page.title,
                "version": {"by": {"displayName": NAMES[page.author]}, "when": page.modified},
                "_links": {"webui": page.path},
            },
            "title": re.sub(f"(?i)({re.escape(words[0])})", r"@@@hl@@@\1@@@endhl@@@", page.title),
            "excerpt": marked,
            "url": page.path,
            "lastModified": page.modified,
            "entityType": "content",
            "resultGlobalContainer": {"title": SPACE_NAMES[page.space], "displayUrl": f"/spaces/{page.space}"},
        }

    # ---- spaces ---------------------------------------------------------------------------------

    def spaces(self, who: str, params: dict[str, str]) -> httpx.Response:
        keys = params["keys"].split(",") if params.get("keys") else None
        mine = sorted(
            (k for k in SPACE_NAMES if who in MEMBERS[k] and (keys is None or k in keys)),
            key=lambda k: SPACE_NAMES[k].lower(),
        )
        start = int(base64.urlsafe_b64decode(params["cursor"]).decode()) if params.get("cursor") else 0
        size = int(params.get("limit", 25))
        page = mine[start : start + size]
        results = [
            {
                "id": SPACE_IDS[k],
                "key": k,
                "name": SPACE_NAMES[k],
                "type": "personal" if k.startswith("~") else "global",
                "status": "current",
                "_links": {"webui": f"/spaces/{k}"},
            }
            for k in page
        ]
        links: dict[str, str] = {"base": BASE}
        if start + size < len(mine):
            cursor = base64.urlsafe_b64encode(str(start + size).encode()).decode()
            links["next"] = f"/wiki/api/v2/spaces?limit={size}&cursor={cursor}"
        return httpx.Response(200, json={"results": results, "_links": links})

    # ---- pages and blog posts -------------------------------------------------------------------

    def content(self, who: str, kind: str, identifier: str, params: dict[str, str]) -> httpx.Response:
        page = next((p for p in self.pages if p.id == identifier and p.kind == kind), None)
        if page is None or not self.sees(who, page):
            return _error(404, "NOT_FOUND")
        wanted = params.get("body-format", "")
        body: dict[str, Any] = {}
        if wanted == "export_view" and page.rendered:
            body = {"export_view": {"representation": "export_view", "value": page.html}}
        elif wanted == "storage":
            body = {"storage": {"representation": "storage", "value": page.storage or page.html}}
        return httpx.Response(
            200,
            json={
                "id": page.id,
                "status": page.status,
                "title": page.title,
                "spaceId": SPACE_IDS[page.space],
                "authorId": page.author,
                "createdAt": "2026-01-01T00:00:00.000Z",
                "version": {"number": 3, "createdAt": page.modified, "authorId": page.author},
                "body": body,
                "_links": {"webui": page.path, "base": BASE},
            },
        )


def _error(status: int, code: str, headers: dict[str, str] | None = None) -> httpx.Response:
    message = "A message that quotes data and must never be echoed: Tangerine notes"
    body = {"errors": [{"status": status, "code": code, "title": message, "detail": message}]}
    return httpx.Response(
        status, content=json.dumps(body).encode(), headers={"Content-Type": "application/json", **(headers or {})}
    )
