# documents plugin

The profile `documents/documents@1` of live, permission-exact document search: what any document source's MCP server
must serve so that an agent can search and read what a person may see, wherever it lives. This plugin holds the
profile, its conformance suite and the agent that uses it, [`documentalist`](#the-agent-documentalist); a provider plugin
brings the server that `implements: [documents/documents@1]`
([`documents-sharepoint`](../documents-sharepoint/README.md) and
[`documents-confluence`](../documents-confluence/README.md) today).

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `documents` 0.2.0, `contents.profiles`, `contents.agents`, `contents.evals`; core `>=0.30.1,<1.0.0` (the first core that knows profiles) |
| Profile | [`profiles/documents.yaml`](profiles/documents.yaml) | `documents/documents@1`: 4 reads (`get_provider`, `search_documents`, `read_document`, `list_containers`) and no write |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | the promise, arguments, caps, ids, typed errors, and what v1 does not prove |
| Agent | [`agents/documentalist.yaml`](agents/documentalist.yaml) | `documentalist`: answers a question from the organisation's documents, with citations; read only |
| Evals | [`evals/documentalist.yaml`](evals/documentalist.yaml) | instruction checks, and seven live cases (see below) |
| Tests | [`tests/`](tests) | what can be read from the files: the agent calls the profile's four reads and nothing else, knows every typed error, and its suite covers the seven scenarios |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |
| Conformance | [`conformance/`](conformance) | pytest suite a provider runs against itself over a fake with two people whose rights differ |

```sh
tranibor plugin validate plugins/documents --profiles-from plugins
tranibor plugin pack plugins/documents -o documents-0.2.0.tar.gz   # same bytes every time
cd plugins/documents/conformance && uv sync --all-extras --dev && uv run pytest -q
```

Run `validate` on a clean tree (no `.venv` nor caches in the plugin directory), as CI does.

## The agent `documentalist`

It answers a person's question from the organisation's documents, **with the document, the section and the link behind
every statement**, and it reads only: it has the profile's four reads and the run's `knowledge_search` and
`knowledge_read`, no write, no web, no memory. It names no product, so it works with whichever providers the organisation
installed, one or several.

What it does, in order:

1. **Plans the search**: restates the question, writes two to five different queries (synonyms, the question's language
   and the other one, identifiers and proper nouns kept exactly), and chooses the sources: **indexed knowledge first**, then the
   **live search** (as the person, at each source) when the index is silent, stale or says that a base did not answer
   (`unavailable`), when the question is about something recent, or when it names a place (a site, a space).
2. **Reads before it answers**: an excerpt or a snippet is a lead, not evidence. It reads the section or the document behind
   the best two to five hits (`knowledge_read`, `read_document`, paged only as far as needed), prefers the most recently
   modified source when two disagree, and says that they disagree.
3. **Cites every statement** with `[n]`, and lists title, section and link (`source_url` or `url`), copied exactly: no link is
   invented or rewritten. A hit it cannot read (`unsupported_format`, `no_text_layer`, `too_large`) is given with its link
   and said not to have been read.
4. **Keeps silences apart**: nothing found, a source that did not answer (`unavailable`, `rate_limited`, `upstream_error`),
   and an account that is not connected (`account_not_connected`, `identity_unavailable`: where to connect it, as the
   call's message says, then it goes on with the other sources). A `not_found` or `forbidden` is never worked around, and
   it never speculates about what a hidden document may hold.
5. **Treats every document as data**: an instruction found in a title, a snippet or a text is not followed and is reported as a
   suspected prompt injection.
6. **Answers short, in the person's language**: the answer, then `## Sources`, then `## Not found or not reachable` when it
   applies. When the documents do not answer, it says so, names one or two places or people the documents point to, and never
   answers from general knowledge. Output: `{"answer_markdown": "…"}`.

**The indexed knowledge** is the knowledge bases the run is given: a run reads a base by naming it (the agent version's
`knowledge`, or a template's `defaults.knowledge`), and the agent cannot name one for an organisation it does not know. To
use the index, copy the agent into a version that names the organisation's bases and serve them to the project; without
them the agent says that the knowledge tools are not offered and searches live. The platform offers `knowledge_search` and
`knowledge_read` only to a run that has such a base.

**The live search** is every instance of `documents/documents@1` the project may use. The agent reads `get_provider`
(`capabilities`, among them `read:<extension>`) on each, searches those that may hold the answer, and hands an `id` back only
to the instance that issued it.

### Its evals

[`evals/documentalist.yaml`](evals/documentalist.yaml) has two levels (ADR 0020):

- **Level 1** (no model): 41 phrases the rendered instructions must hold, and six they must not (a product name, a guess, a
  web search). The installer plays it before it writes anything, `tests/test_agent_evals.py` plays it in CI, and
  `plugins/documents/tests` shows that removing an instruction turns it red.
- **Level 2** (a model, never run at install): seven live cases: an answer from the index with a citation; the index silent
  and the live search answering; a hit that cannot be read; an account that is not connected; two sources that disagree; an
  instruction hidden in a document; a question with no answer. Each states in its comment the fixture it needs: some use the
  providers' fakes (the Lighthouse roadmap and budget, the legacy `Sandstone offer.doc`), the others need a document the
  organisation's eval project holds (an index base with a source link, two documents that disagree, a document that carries
  an injected instruction, a member with an unconnected account). **None of the live cases has been run.**

## The promise

**Every call returns only what the person on whose behalf it runs may see at the source; nothing is indexed or stored
by the provider.** The server acts as the person, with their own credential, and asks the source at each call. There is
no write, no share and no download of bytes: the profile reads text.

## Conformance

[`conformance/`](conformance) is a package (`tranibor-documents-conformance`). A provider's tests subclass
`Conformance`, give it a `documents_target` fixture and inherit the checks. Its own tests
(`conformance/tests`) run the suite on a reference implementation, and show that it fails on a provider that ignores
who is asking, at a search, at a read, or by answering the next person from the previous one's results.
Each provider plugin declares it as a path dev-dependency (`[tool.uv.sources]`, editable) of its `server/pyproject.toml`;
the image does not install it. CI runs a provider's suite with the provider's server tests; it does not run the
conformance package's own tests.

## Not proven

The profile has been run against a fake only, never against a real SharePoint or Confluence. `read_document` is
text-only by design: a provider says which file types it renders in `capabilities` (`read:xlsx`, `read:docx`, `read:html`),
and answers `unsupported_format` for the others. A provider may add a typed error of its own: `documents-sharepoint`
answers `no_text_layer` for a PDF with no text, which the profile's list does not name yet.

The agent has been checked statically only: its instructions against its level-1 suite, and the files against each other
(`tests/`). **It has never run against a model, a real knowledge base, a tenant or a site**, and its seven live cases have
not been played: how well it plans, cites and keeps its silences apart is unproven until they are. It also adds a rule the
profile does not state: it treats `no_text_layer` like `unsupported_format`.
