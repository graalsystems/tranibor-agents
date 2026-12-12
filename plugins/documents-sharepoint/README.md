# documents-sharepoint plugin

The SharePoint and OneDrive server of the [`documents`](../documents/README.md) profile: it serves
`documents/documents@1` through Microsoft Graph **as the person a call is made for**, with their delegated permissions
only, live, with nothing indexed or stored. Install it with the `documents` plugin; any assistant binds a need to it, or
names the profile.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `documents-sharepoint` 0.2.1, requires `documents`; core `>=0.30.1,<1.0.0` |
| Server | [`servers/documents-sharepoint.yaml`](servers/documents-sharepoint.yaml), [`server/`](server) | `implements: [documents/documents@1]`, four reads over Graph, and its `fake` |
| Procedure | [`procedures/connector.mcp.documents-sharepoint.md`](procedures/connector.mcp.documents-sharepoint.md) | the Entra application, its consent, the connector's `user_consent` settings, the two-people test |

```sh
tranibor plugin validate plugins/documents-sharepoint --profiles-from plugins
tranibor plugin pack plugins/documents-sharepoint -o documents-sharepoint-0.2.1.tar.gz   # same bytes every time
cd plugins/documents-sharepoint/server && uv sync --all-extras --dev && uv run pytest -q
```

`validate` reads the whole directory: run it on a clean tree (no `server/.venv` nor caches), as CI does.

## Identity: the person's, never the server's

As in [`microsoft-365`](../microsoft-365/README.md): the connector declares `identity_modes: [user_consent]`; each person
connects their account once in the console, the platform draws an access token for each call and sends it in
`X-Tranibor-User-Token` (the former `X-Choregos-User-Token` from a core before 0.30.0, read when the new one is absent),
next to its own bearer token (`TRANIBOR_SERVER_TOKEN`). That token is the only credential the server sends to Graph, and
only to `https://graph.microsoft.com/v1.0`: a next page elsewhere is refused and the client follows no redirect (the one download redirect is taken by hand, and without the token: see "What it reads"). A call without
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
| `read_document(id, max_chars?, offset?)` | `GET /drives/{d}/items/{i}`, then the workbook API (Excel) or `GET .../content` and its download (the other formats) | the text of the document as Markdown, paged (`max_chars` 1000 to 60000, 20000 by default; `next_offset`) |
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
taken back are dropped; a document's text at most 200000 characters in all (a workbook: 20 sheets, 500 rows and 30
columns each, 200 characters a cell; a CSV: 500 rows and 30 columns; a PDF: 400 pages; a deck: 500 slides), and what
was left out said in the text itself.

**Typed errors**, as `<code>: <why>`: `identity_unavailable` (no person's token, or Graph refused it), `invalid_arguments`
(refused before Graph, or by Graph), `forbidden`, `not_found` (it does not exist, or the person may not see it: Graph
does not say, and neither does the server), `unsupported_format`, `no_text_layer`, `too_large`, `rate_limited` (with Graph's
`Retry-After`), `upstream_error`. Only Graph's error **code** is ever repeated, never its message, which may quote data.

## What it reads

**A search finds every kind of file. `read_document` reads these, as Markdown:**

| File | How | What you get |
|:--|:--|:--|
| Excel `.xlsx` | Graph's **workbook API**, on `graph.microsoft.com`; always | a `##` heading per visible sheet and its used range as a table |
| Word `.docx` | download, then `mammoth` and `markdownify` | headings, paragraphs, lists, tables (the first row as the header), footnotes; pictures, headers and footers are dropped, never embedded |
| PowerPoint `.pptx` | download, then the slides' XML (`defusedxml`) | a `## Slide n: title` per slide, its text (every bullet level, at one level), its tables, its speaker notes |
| PDF `.pdf` | download, then `pypdf` | the **text layer** only, a `## Page n` per page; **no OCR**: a PDF with no extractable text (a scan) answers `no_text_layer` with the document's address; a PDF with a password answers `unsupported_format` |
| `.txt`, `.md` | download | the text (UTF-8, UTF-16 with a BOM, or Windows-1252) |
| `.csv` | download | a table (`,` `;` tab or `|`, sniffed), 500 rows and 30 columns at most, said when clipped |
| `.html`, `.htm` | download, then `markdownify` | headings, lists, tables, code and `http(s)`/`mailto` links; scripts, styles and forms removed |

The seven download formats need **the tenant's SharePoint and OneDrive hosts set on the connector**; Excel does not. Every
other file answers `unsupported_format` and the assistant gives the `url` to open it: the legacy binary formats (`.doc`,
`.xls`, `.ppt`, even when their media type looks modern), Open Document, RTF, Pages, images, archives, a SharePoint page.

### Why a download needs two settings

Microsoft Graph answers a file's `/content` with a **302 to a pre-authenticated address on the tenant's own host**
(`<tenant>.sharepoint.com`, or `<tenant>-my.sharepoint.com` for OneDrive), and the platform opens the network of a plugin's
server only to hosts it can derive from the connector's configuration (the descriptor's `egress`). Two things follow from
the core's contract, and they shape the descriptor:

- `egress` takes `hosts` **or** `from_fields`, never both (its schema allows one key), and a field gives **one** `https`
  address (a list in a field yields no host). So Graph is a field too, **`graph_url`** (an enum of one value,
  `https://graph.microsoft.com`, **required**), and the tenant's two hosts are **`sharepoint_url`** and **`onedrive_url`**,
  optional, each checked by a pattern (`https://<name>.sharepoint.com`, `https://<name>-my.sharepoint.com`; no path, port or
  login). A wildcard is never used: no connector reaches another tenant.
- A connector configured under 0.1.0 has no `graph_url`: it stays `unconfigured` after the upgrade until an administrator sets
  it (`https://graph.microsoft.com`). Without `sharepoint_url` and `onedrive_url` the behaviour is 0.1.0's: Excel only, and a
  Word or PDF file answers `unsupported_format` with a message that names the two settings.

### How a download is made

1. `GET https://graph.microsoft.com/v1.0/drives/{d}/items/{i}/content` with **the person's token**, redirects **not
   followed** by the client. The item's size, read from its metadata first, over **25 MiB** is `too_large` and nothing is
   downloaded.
2. Graph's `Location` is read by hand. It is accepted only when it is `https`, has no login, no port but 443, and its **host
   is exactly (case-insensitive) one of the two set**: no subdomain, no suffix, no other spelling (the standard library's and
   httpx's readings of the address must agree). Any other host answers `upstream_error` that names it and the settings, and
   **nothing is sent there**.
3. The address is fetched **without the person's token** (it carries its own authorisation: a bearer sent to it would be a
   credential given to a host Graph chose), from a client of its own, with no cookie. **One hop at most**: a second redirect is
   refused. The body is streamed under the 25 MiB cap (the announced length first, then the bytes that arrive), and the whole
   download is cut at 60 s.
4. The bytes are converted in this process and dropped. A damaged file is `unsupported_format` (it says it may be corrupt, and
   where to open it), a zip that unpacks to more than 128 MiB or an HTML over 12 MiB is `too_large`, and nothing is a traceback.
   The download address is a capability: it is never logged and never in an error.

A PDF with a text layer whose text is garbled by its fonts (no `ToUnicode` map) is returned as the garbage it extracts: there
is no way to tell. Tables inside a PDF are text in reading order, not a table.

## The fake

`DOCUMENTS_SHAREPOINT_FAKE=1` serves a seeded tenant (`example.test`) from memory, with the rights Graph trims by:
three people (Camille, who is any token that is not special, Alex and Sam, as `fake:<address>`), two sites (`Team` for
all three, `Projects` for Camille and Alex) and, in them, a roadmap and a budget about the word *lighthouse* that both
may see (Sam only the roadmap), a workbook that only Camille may open (*tangerine*) and one that only Alex may
(*graphite*), both on the site they share, a workbook of 120 rows, a legacy Word document (`.doc`, `unsupported_format`),
a workbook of 30 MiB (`too_large`), a workbook of odd cells, one of 600 rows and 40 columns, one of 25 sheets, and four
text files that are **downloaded** (`.txt`, `.md`, `.csv`, `.html`). Graph's `/content` answers a 302 to
`example.sharepoint.test` (or `example-my.sharepoint.test`), which is a host that refuses a request that carries an
`Authorization` header. On the fake, the download hosts default to those two; a test adds the Word, PowerPoint and PDF files it
needs (`FakeFile(content=...)`), built with `python-docx` and `python-pptx` (dev dependencies, never in the image) and a PDF
written by hand. A search is a
400 unless its query has exactly the shape the server builds, so a test that sent an unquoted query would find out.
`fake-expired` is refused (401), `fake-forbidden` (403, a tenant that did not consent), `fake-throttled` (429, retry
after 7 s); `fake:<address>` is that person, and sees nothing for an address that is not one of the three.

The profile's conformance suite ([`plugins/documents/conformance`](../documents/conformance)) runs on it in
`server/tests/test_conformance.py`, over HTTP as the platform calls the server, once as Camille and once as Alex;
`test_scoping.py` shows the suite fails on a tenant that forgets who is asking. The suite asserts nothing about formats
beyond that `search` and `read` are capabilities, and that a document it is told is unreadable answers `unsupported_format`
or `too_large` (here the legacy `.doc` and the 30 MiB workbook).

```sh
cd plugins/documents-sharepoint/server
uv sync --all-extras --dev
uv run ruff check . && uv run ruff format --check . && uv run mypy --strict src && uv run pytest -q
DOCUMENTS_SHAREPOINT_FAKE=1 TRANIBOR_SERVER_INSECURE_DEV=1 uv run tranibor-documents-sharepoint   # local demo, port 8080
```

## Not proven

Nothing here has run against a real Microsoft tenant, and the image has not been built (no Docker where this was
written). What is proven is the server against the fake Graph the tests write, which follows Microsoft's documentation.
Not exercised against a real tenant, and to check first: that `/content` answers a 302 whose host is exactly
`<tenant>.sharepoint.com` or `<tenant>-my.sharepoint.com` for every file of a library, a OneDrive and a site page (a tenant
with a vanity domain, a sovereign cloud, or a CDN host in the redirect would be refused as `upstream_error`: the message names
the host, and `sharepoint_url` takes only `*.sharepoint.com` addresses); that the platform really opens the network to a host
read from a field of this connector (the core's `egress_of` was run on the descriptor, not a cluster's network policy); that
`mammoth`, `pypdf` and the slide reader convert the files the tenant's people actually write. What is covered
(`server/tests/test_realistic_files.py`, files built at test time with `python-docx`, `python-pptx` and a hand-written
PDF, none from an authoring tool): a French Word report (a title, four heading levels in order, accents and typography,
a 5000-character paragraph read whole and paged back, nested bullets, a numbered list, a table, a footnote), a French deck
(four slides in order, three bullet levels, two-line speaker notes, a table, a text box, a slide with notes only), a PDF
(accents, two columns read left then right, table cells, a scanned page among pages with text, which is not `no_text_layer`)
and a PDF of images only (`no_text_layer`), and the size cap at its edge (a file exactly at the cap is read, one byte over
is `too_large`, announced or streamed). What these files show the reader leaves out, said here so that nobody is
surprised: a Word file's header and footer, the `Title` style (plain text, not a heading), the indentation of nested
bullets (Word and PowerPoint: every level is written at one level), and a PDF page with no text (left out without a
note). Still not proven: files saved by Word, PowerPoint, LibreOffice or a PDF printer (styles, SmartArt, text boxes and
shapes in Word, grouped shapes, embedded fonts, a PDF whose text is drawn as outlines or has no usable font map),
a scan read by OCR (there is none), and files of tens of megabytes.
The procedure ("Test it") lists what to check first.
