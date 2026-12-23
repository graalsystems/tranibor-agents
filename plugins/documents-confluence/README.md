# documents-confluence plugin

The Confluence Cloud server of the [`documents`](../documents/README.md) profile: it serves `documents/documents@1`
through Confluence's REST APIs **as the person a call is made for**, with that person's own Atlassian email and API
token, live, with nothing indexed or stored. Install it with the `documents` plugin; any assistant binds a need to it, or
names the profile.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `documents-confluence` 0.1.3, requires `documents`; core `>=0.34.3,<1.0.0` (the first core that accepts `data_class`, ADR 0351; before it: the first core with per-member secrets) |
| Server | [`servers/documents-confluence.yaml`](servers/documents-confluence.yaml), [`server/`](server) | `implements: [documents/documents@1]`, four reads over Confluence, and its `fake` |
| Procedure | [`procedures/connector.mcp.documents-confluence.md`](procedures/connector.mcp.documents-confluence.md) | the connector's `base_url`, each person's email and API token, the two-people test |

```sh
tranibor plugin validate plugins/documents-confluence --profiles-from plugins
tranibor plugin pack plugins/documents-confluence -o documents-confluence-0.1.3.tar.gz   # same bytes every time
cd plugins/documents-confluence/server && uv sync --all-extras --dev && uv run pytest -q
```

`validate` reads the whole directory: run it on a clean tree (no `server/.venv` nor caches), as CI does.

## Identity: the member's own credentials, never the server's

The descriptor declares `member_secret_fields: [email, api_token]` (the core's ADR 0278). Each member types their
Atlassian account email and an API token (created at id.atlassian.com, Security, API tokens) once, in My account; the
platform seals them in the member's name and, on a call made for that person, sends them for that call only, in
`X-Tranibor-Member-Secret-Email` and `X-Tranibor-Member-Secret-Api-Token`, next to its own bearer token
(`TRANIBOR_SERVER_TOKEN`). The server sends them to Confluence as HTTP Basic, and only to the configured site: no redirect
is followed. So Confluence's own permissions apply to each person (spaces, page restrictions), at every call.

There is **no organisation-level token and no fallback**: a call without them, or with half of them, fails with
`identity_unavailable` before anything reaches Confluence, and the message says where to set them. The platform sends
nothing both for a call with no person and for a person who has set nothing, so the server cannot tell them apart and does
not try. The values are never logged (a logging filter masks them in any line), never returned, never in an error, and
there is no former-name header to read: the per-member secrets arrived after the rename.

An Atlassian API token cannot be limited to reads and carries its owner's rights: the server only ever sends `GET`s, and the
procedure tells people to create their own token, never an administrator's or a service account's.

## The tools

| Tool | Confluence | What it returns |
|:--|:--|:--|
| `get_provider()` | none | `{name: documents-confluence, product: Confluence Cloud, capabilities}`; needs no person |
| `search_documents(query, limit?, container?, modified_after?)` | `GET /wiki/rest/api/search?cql=…` (and `GET /wiki/api/v2/spaces?keys=` to check a `container`) | at most 20 pages and blog posts (10 by default), best first, each `{id, title, url, container, snippet, modified_at, author, mime}`; the snippet is Confluence's excerpt as plain text, at most 300 characters |
| `read_document(id, max_chars?, offset?)` | `GET /wiki/api/v2/pages/{id}` or `/blogposts/{id}` with `body-format=export_view` (the stored `storage` format when the site gives no rendered body) | the page as Markdown, paged (`max_chars` 1000 to 60000, 20000 by default; `next_offset`) |
| `list_containers(query?, limit?)` | `GET /wiki/api/v2/spaces` (cursor paging) | the spaces the person sees, at most 50 (20 by default); a space's `id` is its key |

**The id** of a document is `cf1.<base64url of p:<content id> or b:<content id>>` (page or blog post): opaque to an agent, the
same for everyone who may see the page, stable across calls. It comes back from an agent, so it is decoded and checked
against the characters Confluence's own ids use before it goes near a URL; anything else is `invalid_arguments` and nothing
is sent. A container's id is the space key, checked the same way.

**The query** is words, never CQL. The words (runs of letters, digits and underscores; every other character is a separator)
each become a `text ~ "<word>"` of their own, joined by `AND`, under a fixed `type in (page, blogpost)`. Quotes,
backslashes, control characters, `OR`, `NOT`, parentheses, wildcards and field names an agent types are only separators or
words. The restrictions the server adds (`space = "<key>"` after the key was checked, `lastmodified >= "<day>"`) go through
one escaping function (`cql.py`); the exact instant of `modified_after` is checked again on the results, because CQL dates
are days read in the searcher's time zone. An identifier such as `ABC-123` is searched as the words `ABC` and `123`.

**Minimised on the server**: at most 20 documents; snippets of 300 characters of plain text (the highlight markers removed);
titles and names clipped; hits whose address is not on the site or whose id would not be taken back are dropped; a page's
text at most 200000 characters, scripts and styles removed, images reduced to their alt text, links made absolute and only
`http(s)` and `mailto` kept, a table cell flattened to one line.

**Typed errors**, as `<code>: <why>`: `identity_unavailable` (no credentials, or Confluence answered 401: the message says
where to set them), `forbidden` (403), `not_found` (404 or 410, a page that is trashed or a draft, or one the person may
not see: Confluence does not say which, and neither does the server), `invalid_arguments`, `too_large` (an answer over
12 MiB), `rate_limited` (a 429 is retried **once** when `Retry-After` is 10 s or less; otherwise the message says when to
retry), `upstream_error` (including a timeout). Only Confluence's short error code is ever repeated, never its message,
which may quote data. `unsupported_format` never occurs here, and neither does `no_text_layer`, which the profile names for a file
with pages but no extractable text (a scan): a page is read from its storage format, never from a file.

## What it does not do

- It searches and reads **pages and blog posts**. Attachments, comments, whiteboards, databases, Jira macros and a macro that
  renders only in a browser are not read (their text, when there is one, is kept).
- Confluence Cloud only: not Data Center, not Server.
- It reads the **latest version** of a page, current or archived; a draft or a trashed page is `not_found`.
- A search is Confluence's own text search, ranked by Confluence; the server does not rerank.
- No scoped API token: the server sends Basic credentials to the site's own address, which a scoped token refuses.

## The fake

`DOCUMENTS_CONFLUENCE_FAKE=1` serves a seeded site, `example.atlassian.net`, from memory, with the rights Confluence trims
by: three people with their own API tokens (Camille, Alex and Sam, `<email>:<token>` in the tests), three spaces
(`Engineering` for all three, `People & Culture` for Camille and Alex, and Camille's personal space) and, in them, a roadmap
and a budget about the word *lighthouse* (Sam sees only the roadmap), a page restricted to Camille (*tangerine*) and one
restricted to Alex (*graphite*), both in the space the two share, a long page (*marathon*), a runbook that holds a heading, lists,
a table, a code block, links, an image and a script, a blog post, and a trashed page. Special credentials: a wrong token
(401), a deactivated account (403), an account throttled once (429 with `Retry-After`) and one throttled every time. A search
is a 400 unless its CQL has exactly the shape the server builds, so a test that sent an unquoted query would find out. Every
request, and the `Authorization` header it carried, is recorded.

The profile's conformance suite ([`plugins/documents/conformance`](../documents/conformance)) runs on it in
`server/tests/test_conformance.py`, over HTTP as the platform calls the server, once as Camille and once as Alex;
`test_scoping.py` proves that the suite **fails** on a site that forgets who is asking, on one that does not check rights
when a page is opened, and on one that ignores page restrictions. The one conformance test about unreadable formats is skipped:
every page this provider can reach is readable.

The server image is built from [`server/Dockerfile`](server/Dockerfile) by CI, which signs it and fills the digest in the
descriptor; the zero digest in the repository is never pullable.

## Not proven

Everything here is from Atlassian's documentation and the fake. It has **never run against a real Confluence Cloud site**,
and no image has been built (the environment this was written in has no container runtime). The procedure lists what to check
on the first site: that Basic credentials made of an email and an unscoped API token are accepted by `/wiki/rest/api/search`
and the v2 endpoints, that a search returns `resultGlobalContainer`, `lastModified` and the highlight markers, that
`export_view` is returned for the pages a person may open and a 404 for the others, and that the space listing's cursor
paging behaves as the fake's.
