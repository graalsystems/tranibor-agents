# documents plugin

The profile `documents/documents@1` of live, permission-exact document search: what any document source's MCP server
must serve so that an agent can search and read what a person may see, wherever it lives. This plugin holds only the
profile and its conformance suite; a provider plugin brings the server that `implements: [documents/documents@1]`
([`documents-sharepoint`](../documents-sharepoint/README.md) and
[`documents-confluence`](../documents-confluence/README.md) today), and the agents that use it come with the
workflows that need them.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `documents` 0.1.0, `contents.profiles`; core `>=0.30.1,<1.0.0` (the first core that knows profiles) |
| Profile | [`profiles/documents.yaml`](profiles/documents.yaml) | `documents/documents@1`: 4 reads (`get_provider`, `search_documents`, `read_document`, `list_containers`) and no write |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | the promise, arguments, caps, ids, typed errors, and what v1 does not prove |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |
| Conformance | [`conformance/`](conformance) | pytest suite a provider runs against itself over a fake with two people whose rights differ |

```sh
tranibor plugin validate plugins/documents --profiles-from plugins
tranibor plugin pack plugins/documents -o documents-0.1.0.tar.gz   # same bytes every time
cd plugins/documents/conformance && uv sync --all-extras --dev && uv run pytest -q
```

Run `validate` on a clean tree (no `.venv` nor caches in the plugin directory), as CI does.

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
