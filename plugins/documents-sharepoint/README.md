# documents-sharepoint plugin

The SharePoint and OneDrive server of the [`documents`](../documents/README.md) profile: it serves
`documents/documents@1` through Microsoft Graph **as the person a call is made for**, with their delegated permissions
only, live, with nothing indexed or stored. Install it with the `documents` plugin; any assistant binds a need to it, or
names the profile.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `documents-sharepoint` 0.1.0, requires `documents`; core `>=0.30.1,<1.0.0` |
| Server | [`servers/documents-sharepoint.yaml`](servers/documents-sharepoint.yaml), [`server/`](server) | `implements: [documents/documents@1]`, four reads over Graph, and its `fake` |
| Procedure | [`procedures/connector.mcp.documents-sharepoint.md`](procedures/connector.mcp.documents-sharepoint.md) | the Entra application, its consent, the connector's `user_consent` settings, the two-people test |

```sh
tranibor plugin validate plugins/documents-sharepoint --profiles-from plugins
tranibor plugin pack plugins/documents-sharepoint -o documents-sharepoint-0.1.0.tar.gz   # same bytes every time
cd plugins/documents-sharepoint/server && uv sync --all-extras --dev && uv run pytest -q
```

`validate` reads the whole directory: run it on a clean tree (no `server/.venv` nor caches), as CI does.

## Identity: the person's, never the server's

As in [`microsoft-365`](../microsoft-365/README.md): the connector declares `identity_modes: [user_consent]`; each person
connects their account once in the console, the platform draws an access token for each call and sends it in
`X-Tranibor-User-Token` (the former `X-Choregos-User-Token` from a core before 0.30.0, read when the new one is absent),
next to its own bearer token (`TRANIBOR_SERVER_TOKEN`). That token is the only credential the server sends to Graph, and
only to `https://graph.microsoft.com/v1.0`: a next page elsewhere is refused and no redirect is followed. A call without
it fails with `identity_unavailable` before anything reaches Graph. The server holds no secret, no client credential, no
index, no cache and no storage; what was searched for is never logged.

The consent is schema-checked so it cannot widen: `user_consent` only, one tenant's endpoints (never `common`), and
**exactly** three delegated scopes: `offline_access`, `Files.Read.All`, `Sites.Read.All`. Search of files needs the last two
together; they are delegated, so they reach what the signed-in person can already open. Nothing here writes.

## The tools

| Tool | Graph | What it returns |
|:--|:--|:--|
| `get_provider()` | none | `{name: documents-sharepoint, product, capabilities}`; needs no person |
| `search_documents(query, limit?, container?, modified_after?)` | `POST /search/query` (`driveItem`), `GET /sites/{id}` for the sites' names and a filter's address | at most 20 documents (10 by default), best first, each `{id, title, url, container, snippet, modified_at, author, mime}`; the snippet is Graph's summary as plain text, at most 300 characters |
| `read_document(id, max_chars?, offset?)` | `GET /drives/{d}/items/{i}`, then the workbook API | the text of an Excel workbook as Markdown tables, paged (`max_chars` 1000 to 60000, 20000 by default; `next_offset`) |
| `list_containers(query?, limit?)` | `GET /sites?search=` | the sites the person sees, at most 50 (20 by default) |

**The id** of a document is `sp1.<drive id>.<item id>`, each part base64url: opaque to an agent, reversible here, the same
for everyone who may see the document, stable across calls. It comes back from an agent, so it is checked before it goes
near a URL: it is decoded, and each part must be made of the characters Graph's ids use (no dot, slash, percent, space or
query character); anything else is `invalid_arguments`, and nothing is sent. A container's id is Graph's site id
(`<host>,<guid>,<guid>`), checked the same way.

**The query** is words, never KQL. Each word is sent as a quoted phrase of its own (`("annual" "report")`), quotes,
backslashes and control characters taken out; `AND`, `OR`, `NOT`, `path:`, wildcards and parentheses an agent types are
only words. The restrictions the server adds are built from values it checked: the site's address as Graph gave it
(`AND path:"<address>"`) and the UTC day of `modified_after` (`AND LastModifiedTime>=<day>`), the exact instant being
checked again on the results. Whatever the query says, Graph still returns only what the person may see.

**Minimised on the server**: at most 20 documents; snippets of 300 characters of plain text (Graph's highlight markup
removed); titles, names and addresses clipped; folders and hits whose address is not `https` or whose id would not be
taken back are dropped; a workbook's text at most 200000 characters in all, 20 sheets, 500 rows and 30 columns each,
200 characters a cell, and what was left out said in the text itself.

**Typed errors**, as `<code>: <why>`: `identity_unavailable` (no person's token, or Graph refused it), `invalid_arguments`
(refused before Graph, or by Graph), `forbidden`, `not_found` (it does not exist, or the person may not see it: Graph
does not say, and neither does the server), `unsupported_format`, `too_large`, `rate_limited` (with Graph's
`Retry-After`), `upstream_error`. Only Graph's error **code** is ever repeated, never its message, which may quote data.

## What it reads

**A search finds every kind of file; `read_document` reads Excel workbooks (`.xlsx`) only.** This is a limit of the
network, kept on purpose. Microsoft Graph answers a file's `/content` with a redirect to a pre-authenticated address on the
tenant's own SharePoint host (`<tenant>.sharepoint.com`, `<tenant>-my.sharepoint.com`), and `egress.hosts` of the server
is `graph.microsoft.com` alone: a host per tenant is a configuration the schema can express (`egress.from_fields`) only
instead of the Graph host, not beside it, and a wildcard would let this connector reach every SharePoint tenant. So the
server never asks for `/content`, follows no redirect, and reads what Graph itself serves as JSON: the **workbook API**
(`/workbook/worksheets`, `usedRange`, `range`), which gives a workbook's cells. Every other file (Word, PDF, PowerPoint,
text, a SharePoint page) answers `unsupported_format` and the assistant gives the `url` to open it.

Reading Word, PDF and text would take a deliberate, reviewed change: an egress to the tenant's SharePoint hosts (a
configuration field and `egress.from_fields`, or an explicit host), a size cap and a timeout on the download, and a text
converter in the image (`markitdown`, MIT, is the candidate; none is installed now, and the image stays small). Nothing
in this version prepares it but the `unsupported_format` code and the `read:xlsx` capability.

## The fake

`DOCUMENTS_SHAREPOINT_FAKE=1` serves a seeded tenant (`example.test`) from memory, with the rights Graph trims by:
three people (Camille, who is any token that is not special, Alex and Sam, as `fake:<address>`), two sites (`Team` for
all three, `Projects` for Camille and Alex) and, in them, a roadmap and a budget about the word *lighthouse* that both
may see (Sam only the roadmap), a workbook that only Camille may open (*tangerine*) and one that only Alex may
(*graphite*), both on the site they share, a workbook of 120 rows, a Word document (`unsupported_format`), a workbook of
30 MiB (`too_large`), a workbook of odd cells, one of 600 rows and 40 columns, and one of 25 sheets. A search is a
400 unless its query has exactly the shape the server builds, so a test that sent an unquoted query would find out.
`fake-expired` is refused (401), `fake-forbidden` (403, a tenant that did not consent), `fake-throttled` (429, retry
after 7 s); `fake:<address>` is that person, and sees nothing for an address that is not one of the three.

The profile's conformance suite ([`plugins/documents/conformance`](../documents/conformance)) runs on it in
`server/tests/test_conformance.py`, over HTTP as the platform calls the server, once as Camille and once as Alex;
`test_scoping.py` shows the suite fails on a tenant that forgets who is asking.

```sh
cd plugins/documents-sharepoint/server
uv sync --all-extras --dev
uv run ruff check . && uv run ruff format --check . && uv run mypy --strict src && uv run pytest -q
DOCUMENTS_SHAREPOINT_FAKE=1 TRANIBOR_SERVER_INSECURE_DEV=1 uv run tranibor-documents-sharepoint   # local demo, port 8080
```

## Not proven

Nothing here has run against a real Microsoft tenant, and the image has not been built (no Docker where this was
written). What is proven is the server against the fake Graph the tests write, which follows Microsoft's documentation.
The procedure ("Test it") lists what to check first on a real tenant.
