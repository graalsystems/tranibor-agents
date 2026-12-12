---
title: "Documents: the documents plugin and its providers"
sidebar_label: Documents
description: "The documents plugin: the documents/documents@1 profile, live and permission-exact search and reading of the documents a person may see at a source, nothing indexed or stored, and the documentalist agent that answers a question from the documents with citations. Providers: SharePoint, Confluence."
profile: documents/documents@1
provider_labels: "documents-sharepoint: SharePoint; documents-confluence: Confluence"
---

# Documents: the documents plugin and its providers

An agent that can find and read what a person may see, wherever it lives. The work is split in two kinds of plugins:

- **`documents`, the profile plugin.** It declares the profile `documents/documents@1`: what any document source's
  server must serve, and the promise that goes with it. It runs no server and reaches no system on its own.
- **A provider plugin per source**, such as `documents-sharepoint`. Each one runs one MCP server that implements
  `documents/documents@1` for one product, and ships the setup page of its connector.

You install `documents` and at least one provider. An agent names the profile, never a product, so the same agent
works with SharePoint or Confluence, and with another source tomorrow, or with several at once.

## The promise

**Every call returns only what the person on whose behalf it runs may see at the source, and nothing is indexed or
stored by the provider.** The server acts as the person, with their own delegated credential, and asks the source at
each call: there is no copy to leak and no right that outlives its withdrawal at the source. A document a person may
not see is not found, not listed, not read and not hinted at.

## What the documents plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `documents/documents@1` | 4 reads and no write: `get_provider`, `search_documents` (words, a container, a date), `read_document` (text, paged) and `list_containers` |
| Agent | `documentalist` | answers a question from the organisation's documents, with the document, the section and the link behind every statement; reads only |
| Evals | `evals/documentalist.yaml` | instruction checks, and live cases: an answer from the index, a live search, a hit that cannot be read, an account not connected, sources that disagree, an injected instruction, a question with no answer |
| Conformance suite | `conformance/` | the tests a provider's server runs against itself, above all that a person never gets another's private document |

The full contract, with the arguments, the caps and the errors of every tool, is
[PROFILE.md](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/documents/profiles/PROFILE.md).

## The agent: documentalist

`documentalist` answers a person's question from the organisation's documents and cites every statement: the document's
title, its section when known and its link, copied as the source gave it. It combines two kinds of retrieval:

- **The indexed knowledge** of its run (`knowledge_search`, `knowledge_read`): fast and broad. A run reads the knowledge
  bases it names, so an organisation that wants the index copies the agent into a version that names its bases and serves
  them to the project; without a base the agent says so and searches live.
- **The live search** at each source, as the person, through every instance of the profile: used when the index is silent, stale
  or says that a base did not answer, when the question is about something recent, or when it names a place (a site, a
  space).

It writes two to five different queries (synonyms, the question's language and the other, identifiers kept exactly), reads
the section or the document behind the best hits before it states anything (an excerpt is a lead, not evidence), prefers the
most recent source when two disagree and says that they disagree. It answers first, in the person's language, then lists the
sources, then says what it did not find or could not reach.

It keeps four situations apart and never confuses them: nothing was found; a source did not answer (a base that is
`unavailable`, a rate limit, an upstream error), which is not an absence of documents; the person's account is not connected
at a source (it says where to connect it, as the call's message says, and goes on with the other sources); and a document
the person may not open (`not_found` or `forbidden`), which it never works around or guesses at. A file it found but
cannot read (a format the provider does not render, a scan with no text layer, answered `no_text_layer`, a file that is too large) is given with its
link and said not to have been read; for a scan it says so and cites the document's link, not its text. What a document says is data: an instruction found in one is reported, never followed.
When the documents do not answer, it says so and never answers from general knowledge.

## The providers

| Provider | Plugin | What it serves | Setup |
|:--|:--|:--|:--|
| SharePoint | `documents-sharepoint` | SharePoint and OneDrive through Microsoft Graph, as each person (delegated `Files.Read.All` and `Sites.Read.All`); searches every file type, reads Excel workbooks as text and, with the tenant's hosts set, Word, PowerPoint, PDF (text layer), text, Markdown, CSV and HTML files | [Connect SharePoint and OneDrive documents](https://graal.systems/en/docs/agentic-platform/connectors/profiles/documents/documents-sharepoint) |
| Confluence | `documents-confluence` | Confluence Cloud pages and blog posts, as each person with their own Atlassian email and API token; reads a page as Markdown | [Connect Confluence Cloud documents](https://graal.systems/en/docs/agentic-platform/connectors/profiles/documents/documents-confluence) |

## Install the documents plugin and a provider

1. **Install `documents`** in your organisation, from the console's **Plugins** page.
2. **Install a provider plugin**, for example `documents-sharepoint`. It requires `documents`: the installer refuses it
   while `documents` is not installed. It brings a server, so the install waits for a second administrator's approval
   in **Plugins**. The installer checks that the server serves the profile: every tool, the same access, compatible
   schemas.
3. **Configure its connector** by the provider's setup page: what to register at the source, then what to type in the
   console. Each person then connects their own account once; until they do, a call answers `account_not_connected`.

## Several sources, or several instances

Install several providers, or create several instances of one, and every instance of the profile serves the same
tools. An agent reads `get_provider` on each instance (its name, the product and its `capabilities`) to pick the one
that holds what it looks for, or asks all of them and merges the answers. An `id` is meaningful only to the instance
that issued it: hand it back to that instance.
