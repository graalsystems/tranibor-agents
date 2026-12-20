---
id: connector.mcp.articles-devto
title: Connect dev.to, as the organisation's account
applies_to: {connector: mcp/articles-devto}
audience: org_admin
version: 1
reviewed: 2026-12-20
vendor_docs:
  - {title: "Forem API V1", url: "https://developers.forem.com/api/v1"}
  - {title: "DEV Community API keys", url: "https://dev.to/settings/extensions"}
egress: ["dev.to"]
values: ["api_url", "org"]
fields:
  api_key: "the organisation's dev.to API key: a sealed secret, sent to dev.to only"
  daily_write_limit: "optional: the most drafts and publications the server writes in one UTC day (10 by default)"
  instance: "optional: the name get_provider reports (devto by default)"
  entity: "optional: the organisation this instance publishes for"
---

## Before you start

This is the **dev.to provider** of the `articles` plugin: its server implements the profile `articles/articles@1`.
Install `articles` first, then `articles-devto` (Catalogue, **Plugins**). The server runs in the platform; there is
nothing to host. A plugin that brings a server needs a second person's approval.

- **A dev.to account for the organisation**, not a person's: every article the server writes is signed by it. Someone
  who holds its sign-in creates the API key.
- What the server does: it reads the account's articles and their figures, writes a **draft** (seen by nobody but the
  account), **publishes** it and **withdraws** it, each write approved by a person in Tranibor first. It comments,
  reacts and follows nothing.
- **dev.to cannot delete an article through its API.** Undoing a publication makes the article a draft again; a draft
  nobody wants is deleted by a person on dev.to.
- **Medium is not a provider**: it has no API to write. A person imports the article into Medium from its canonical
  address with Medium's import tool.
- This procedure is written from the Forem API documentation and the plugin's fake platform; it has not yet been run end
  to end against dev.to.

## At dev.to

1. Sign in as the organisation's account. **Settings**, **Extensions**, **DEV Community API Keys**: give the key a
   description (`tranibor`) and **Generate API Key**.
2. Copy the key once and store it in your secret manager. It acts as the whole account: whoever holds it can write and
   publish as the organisation.
3. To revoke it, **Revoke** next to it on the same page: the next call answers `refused: unauthorized`.

## Permissions

- **One account, the organisation's.** dev.to's keys have no scopes: the key can do anything the account can. The server
  only serves the profile's seven operations, and the platform refuses any other tool.
- **Every write waits for a person's approval** (`human_approval: true`), a floor an organisation can raise and never
  lower. Publishing takes two approvals: the draft, which the person opens at its `url` and reads as dev.to renders it,
  then the publication.
- **Idempotence.** dev.to takes no idempotency key. The server remembers each draft's `action_key` while it runs, and
  before writing it looks for an article of the account at the same `canonical_url` (else a draft with the same title):
  a replay writes nothing.
- **Limits.** A title of at most 128 characters, at most 4 tags of lower-case letters and digits. The server's
  `daily_write_limit` (10 by default) stops a looping workflow; dev.to's own 429 answers `rate_limited` and is never
  retried at once.
- The key is sent to `dev.to` only; the server stores nothing.

## In Tranibor

1. **Install and configure the connector.** The plugin's install created the connector `articles-devto`. Set its
   `api_key` (a secret field, sealed by the platform) and, if you want, `entity` to the organisation's name, in
   Connectors, `articles-devto`, or with `PATCH {{api_url}}/api/v1/orgs/{{org}}/connectors/articles-devto`. Allow
   `dev.to` in the organisation's network bounds.
2. **Bind it.** An assistant or a workflow that publishes articles binds its need of the `articles/articles@1` profile
   to this connector. Its tools are `<need>__create_draft`, `<need>__publish_article` and the others of the profile.

## Test it

1. Ask for the organisation's dev.to articles: `list_articles` lists them, drafts and published, most recent first.
2. Ask for a draft of an article already on the organisation's site, with its address as `canonical_url`. Approve it in
   Tranibor, open the draft's `url` on dev.to (signed in as the account) and read it.
3. Ask for the same draft again (a replay): nothing new on dev.to (`created: false`).
4. Ask to publish it and approve: it is public. Ask for its figures a day later.
5. Undo it: the compensation `unpublish_article` asks for approval, then the article is a draft again.

## When it fails

- **`refused: not_configured`**: the connector has no `api_key` yet.
- **`refused: unauthorized`**: dev.to refused the key (revoked, or the account was suspended). Generate a new one and set
  it on the connector.
- **`refused: rejected`**: dev.to refused the content; its reason follows (a tag it does not accept, a cover image it
  cannot fetch).
- **`refused: too_long`**, **`refused: too_many_tags`**: refused before anything reached dev.to; shorten the title, keep
  four tags.
- **`not_found`**: the article is not the account's, or was deleted on dev.to by a person.
- **`rate_limited`**: dev.to asked to wait, or the server's `daily_write_limit` is reached. Retry later, never at once.
