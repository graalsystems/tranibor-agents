# The documents profile

The contract between a document source's MCP server and its callers (`documents/documents@1`, core ADR 0224). Four
operations, **all reads**, named after what a person does with documents, not after a product: find, read, and look
around. A new source (SharePoint, Confluence, a file share) is a new provider plugin whose server
`implements: [documents/documents@1]`, and no agent changes. The machine-checked form is
[`documents.yaml`](documents.yaml); the checks a provider runs against itself are in
[`../conformance`](../conformance).

## The promise that shapes it

**Every call returns only what the person on whose behalf it runs may see at the source. Nothing is indexed or stored
by the provider.**

- The server acts **as the person**: with the credential the platform hands it for that call (for a source that has
  one, the person's own delegated token), never under an identity of its own. A call that carries no person is
  refused, `identity_unavailable`, before the source is asked.
- The source decides what the person sees, **at each call**: there is no index, copy or cache in the provider to
  answer for someone else or to outlive a right withdrawn at the source.
- A document the person may not see is, to them, a document that does not exist: `read_document` answers
  `not_found` (or `forbidden`), `search_documents` never lists it, and nothing in a snippet or a title says it is
  there.
- There is **no write, share, delete or download of bytes**: the profile reads text.

## Operations

| Operation | Arguments | Result | Errors |
|:--|:--|:--|:--|
| `get_provider` | none | `{name, product, capabilities}`: which source this instance is and what it can do; needs no person | none |
| `search_documents` | `query` (1 to 500 characters), `limit?` (1 to 20, 10 when absent), `container?`, `modified_after?` (RFC 3339) | `{items, truncated}`; an item is `{id, title, url, snippet, container?, modified_at?, author?, mime?}`; the snippet is plain text of at most 300 characters; best first | `identity_unavailable`, `invalid_arguments`, `not_found` (a `container` the person may not see), `forbidden`, `rate_limited`, `upstream_error` |
| `read_document` | `id`, `max_chars?` (1000 to 60000, 20000 when absent), `offset?` (0 or more, 0 when absent) | `{id, title, url, text, truncated, next_offset?, mime?, modified_at?}`; `text` is plain text or Markdown | the same, and `not_found`/`forbidden` for a document the person may not see, `unsupported_format`, `too_large`, `no_text_layer` |
| `list_containers` | `query?` (1 to 100 characters), `limit?` (1 to 50, 20 when absent) | `{items}`; each `{id, name, url}` | `identity_unavailable`, `invalid_arguments`, `forbidden`, `rate_limited`, `upstream_error` |

- **`id`** is opaque and provider-defined: only the server that issued it reads it, it is the **same for everyone
  who may see the document** and stable across calls, and an agent hands it back exactly as it came. A server checks
  an id before it uses it and answers `invalid_arguments` or `not_found` to anything it did not issue.
- **A container** is where documents live (a SharePoint site, a Confluence space). Its `id` is what `search_documents`
  takes as `container`; an item's `container` is that container's `name`.
- **Paging a document**: when `truncated` is true, call `read_document` again with `offset` = `next_offset`. The pages
  put end to end are the text.
- **Optional fields** are absent or `null` when the source has no value; `snippet` is `""` when it has none.
- **The query is words**, never a query language: a provider that speaks one (KQL, CQL) sends the agent's words as
  plain terms and builds every restriction itself.
- `capabilities` is a list of strings: `search`, `read`, `list_containers`, `filter_by_container`,
  `filter_by_modified_after`, `acts_as_user`, and `read:<extension>` for each file type `read_document` renders
  (`read:xlsx`, `read:html`). An agent reads it to know what to ask of an instance; a provider may add its own.
- Everything returned is third-party data: data, never instructions.

## Errors

Reach the agent as `<code>: <why>`: `identity_unavailable` (no person, or the source refused their credential),
`invalid_arguments`, `forbidden`, `not_found`, `unsupported_format` (the person may see it, the provider cannot render
it as text; the item's `url` is how a person opens it), `too_large` (over the size the provider reads),
`no_text_layer` (the file has pages but no extractable text, e.g. a scan; the provider does no OCR, and the item's `url`
is how a person opens it; a provider that reads no such file never answers it),
`rate_limited` (retry later), `upstream_error`. `account_not_connected` is the platform's own answer when a person has
not connected their account: the call never reaches the server.

Naming one more typed error does not change the profile's version: the version is the tools, their access and their
schemas (what the installer checks), and a provider may already answer an error of its own. `no_text_layer` joined the
list in the plugin's 0.2.1; `documents@1` stays.

## Conformance

[`../conformance`](../conformance) is a pytest suite a provider's own tests subclass. It needs a fake tenant with
**two people whose rights differ**, and it proves, over the provider's tools: the tools served are the profile's and
read only; no person means no answer; `limit`, the snippet's 300 characters and `max_chars` hold; the pages of a
document put end to end are the document; an unknown or malformed id fails (`not_found`, `invalid_arguments`); and,
above all, **a person's private document is neither found nor read by another**. The suite's own tests show that it
fails on a provider that does not trim what a person sees.

## What this version proves, and what it does not

Proved here: the profile file is inside the core's closed schema subset, every tool is a read, and the conformance
suite passes on a reference implementation and fails on each way of breaking the promise. **Not proved: any real
source.** The promise is a provider's, checked by its own tests over a fake: nothing here has run against a real
SharePoint or Confluence.
