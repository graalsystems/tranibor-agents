---
id: connector.mcp.documents-confluence
title: Connect Confluence Cloud documents, as each person
applies_to: {connector: mcp/documents-confluence}
audience: org_admin
version: 1
reviewed: 2026-12-12
vendor_docs:
  - {title: "Manage API tokens for your Atlassian account", url: "https://support.atlassian.com/atlassian-account/docs/manage-api-tokens-for-your-atlassian-account/"}
  - {title: "Confluence Cloud REST API v2", url: "https://developer.atlassian.com/cloud/confluence/rest/v2/intro/"}
  - {title: "Confluence Cloud REST API v1: search content by CQL", url: "https://developer.atlassian.com/cloud/confluence/rest/v1/api-group-search/"}
  - {title: "Advanced searching using CQL", url: "https://developer.atlassian.com/cloud/confluence/advanced-searching-using-cql/"}
  - {title: "Basic auth for REST APIs", url: "https://developer.atlassian.com/cloud/confluence/basic-auth-for-rest-apis/"}
  - {title: "Confluence Cloud rate limiting", url: "https://developer.atlassian.com/cloud/confluence/rate-limiting/"}
egress: ["<site>.atlassian.net, from the connector's base_url"]
values: ["org"]
fields:
  base_url: "https://<your site>.atlassian.net/wiki: the only host this connector reaches, and where each person's email and API token are sent"
---

## Before you start

This is the **Confluence provider** of the `documents` plugin: its server, `documents-confluence`, implements the
profile `documents/documents@1` for the pages and blog posts of Confluence Cloud. Install both plugins in your
organisation (Catalogue, **Plugins**): `documents` first, then `documents-confluence`, which requires it. The server
runs in the platform; there is nothing to host. A plugin that brings a server needs a second person's approval. The
`documents` plugin's page on the documentation site says what the profile promises and how to combine this provider
with another source.

You also need:

- A Confluence **Cloud** site (`<site>.atlassian.net`). Data Center and Server are not served.
- A Tranibor core of 0.31.7 or later: each person's own credentials are sent to the server by the platform's
  per-member secrets, which earlier cores do not have.
- Read what this provider promises, and what it does not do, before you give anyone access:
  - **Live and permission-exact.** Every call is made with the person's own Atlassian email and API token, so
    Confluence returns only what that person may open: the spaces they belong to, minus the pages restricted away from
    them. A right withdrawn in Confluence is gone at the next call. The server keeps no index, no copy, no cache and no
    log of what was searched.
  - **No shared account.** There is no organisation-level token: a person who has set nothing gets
    `identity_unavailable`, with the place to set it. An API token carries the rights of its owner: tell people to
    create theirs under their own account, never an administrator's or a service account's.
  - **It reads pages and blog posts**, as Markdown (headings, lists, tables, code blocks and links kept, links made
    absolute). It does not search or read attachments, comments, whiteboards, databases or Jira content, and a page's
    macros that render only in a browser (a dynamic list, a chart) come out as their text or nothing.
  - **It writes nothing.** Its four tools are reads.
- This procedure was written from Atlassian's documentation and the plugin's fake site; it has **not** been run
  against a real site (see the end of "Test it").

## At Atlassian

Nothing to register: this provider uses Atlassian's own API tokens, one per person. An administrator should check
only that API token creation is not disabled for the organisation (admin.atlassian.com, Security, API token controls:
tokens are allowed, and may be given an expiry your policy accepts), and that the people who will use it have access to
Confluence.

## Permissions

- Each person's token acts as that person, with the permissions of their Confluence account: nothing wider, and
  nothing the person could not do in the browser. Atlassian API tokens cannot be limited to read-only: the server only
  ever sends reads, and a leaked token would be revoked at id.atlassian.com, Security, API tokens.
- The provider writes nothing: its four tools are reads (`get_provider`, `search_documents`, `read_document`,
  `list_containers`), none needs an approval and none has an undo.
- The server stores nothing. It returns at most 20 documents per search, snippets of at most 300 characters as plain
  text, and at most 60000 characters of a page's text per call.
- The credentials are sent to the connector's own site and to nothing else: no redirect is followed, and the server
  never logs or returns them.

## In Tranibor

1. **The network (administrator).** Allow your site's host, `<site>.atlassian.net`, in the organisation's network
   bounds (the platform checks each host against them when `base_url` is typed).
2. **Configure the connector.** The plugin's install created the connector `documents-confluence`. Set its
   configuration (Connectors, `documents-confluence`, or `PATCH {{api_url}}/api/v1/orgs/{{org}}/connectors/documents-confluence`
   with a `config` body) to:

   ```yaml
   base_url: https://<your site>.atlassian.net/wiki
   ```

   It accepts `https://<site>.atlassian.net` and `https://<site>.atlassian.net/wiki` only (no other domain, no port,
   no path). The platform opens the network to that host from this field. Until it is set, the connector is
   unconfigured.
3. **Bind it.** An assistant that needs documents binds its need to this connector, or names the profile
   `documents/documents@1` and lets every instance of it answer. Its tools are `<need>__search_documents`,
   `<need>__read_document`, `<need>__list_containers` and `<need>__get_provider`.
4. **Each person sets their own credentials** once, in Tranibor, My account, connector secrets, for
   `documents-confluence`: their Atlassian account **email**, and an **API token** they create at
   `https://id.atlassian.com/manage-profile/security/api-tokens` (Create API token, a name such as `tranibor`, an expiry).
   The token is sealed in their name and never shown again. Until they do, a tool answers `identity_unavailable`
   with this instruction, and the assistant goes on without the source.

## Test it

Use two people whose rights differ: Alex belongs to a space Camille does not, or has a page restricted to him.

1. As Alex, ask an assistant bound to the connector to find a word that only that page holds: it calls
   `search_documents` and lists the page with its snippet, its space and its address.
2. As Camille, ask for the same word: the page is **not** in the answer, and asking to read it by the id Alex's
   search gave answers `not_found`. This is the check that matters: do it before anyone else relies on the connector.
3. Ask for the spaces Camille sees (`list_containers`), then for the same word inside one of them (`container`).
4. Ask to read a page of your own with a heading, a list, a table, a code block and a link: the text comes as Markdown,
   and the link is a full address.
5. Remove Camille's API token in My account: the next call answers `identity_unavailable` and nothing reaches
   Atlassian. Set a wrong one: the answer is `identity_unavailable` too, and says the token may be mistyped or revoked.

**Not confirmed.** Everything above is from Atlassian's documentation and the plugin's fake; it has not run against a
real site. On the first one, check:

- that `GET /wiki/rest/api/search` with a CQL of `type in (page, blogpost) AND text ~ "word"` answers for a Basic
  credential made of the email and an API token, and returns `resultGlobalContainer`, `lastModified`, `url` and
  highlight markers (`@@@hl@@@`) in the excerpt (the server tolerates their absence: the space is then empty);
- that `GET /wiki/api/v2/pages/{id}?body-format=export_view` returns the rendered body for a page the person may open,
  and a 404 for one they may not (the server tolerates a site that gives only the `storage` body);
- that `GET /wiki/api/v2/spaces` lists the spaces the person sees, with the `keys` filter used to check a container;
- that an API token created with scopes (Atlassian's newer scoped tokens) is not used: this server sends Basic
  credentials to the site's own address, which a scoped token refuses; create an unscoped token.

## When it fails

- **`identity_unavailable`**: the person has set no email or no API token, or Confluence refused them (401): the token
  is mistyped, expired or revoked, or the email is not the account's. The message says where to set them.
- **`forbidden`**: the account is deactivated or the site refuses it (403). Check the person in Atlassian's admin.
- **`not_found`** on a page the person was just told about: they may no longer see it, or it was deleted, moved to the
  trash or restricted. Confluence does not say which, and neither does the server.
- **`invalid_arguments`**: a malformed id or an argument out of range, or a query Confluence refused.
- **`too_large`**: a page whose rendered body is over 12 MiB. Open it at its `url`.
- **`rate_limited`**: Atlassian throttled the calls. The server waits once when Atlassian asks for at most 10 seconds,
  then answers with when to retry.
- **`upstream_error`**: Confluence answered an error, or could not be reached. Check that `base_url` is the site's
  address, and that the platform's network allows its host.
