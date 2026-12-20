---
id: connector.mcp.social-mastodon
title: Connect Mastodon, as each member
applies_to: {connector: mcp/social-mastodon}
audience: org_admin
version: 1
reviewed: 2026-12-20
vendor_docs:
  - {title: "Posting a new status", url: "https://docs.joinmastodon.org/methods/statuses/#create"}
  - {title: "Deleting a status", url: "https://docs.joinmastodon.org/methods/statuses/#delete"}
  - {title: "OAuth scopes", url: "https://docs.joinmastodon.org/api/oauth-scopes/"}
  - {title: "Instance configuration", url: "https://docs.joinmastodon.org/methods/instance/#v2"}
  - {title: "Rate limits", url: "https://docs.joinmastodon.org/api/rate-limits/"}
egress: ["mastodon.social"]
values: ["public_url", "org"]
fields:
  instance_url: "the Mastodon instance the accounts live on, for example https://mastodon.social"
  daily_post_limit: "optional: the most posts the server publishes in one UTC day (10 by default)"
  instance: "optional: the name get_provider reports (mastodon by default)"
  entity: "optional: the organisation this instance publishes for"
---

## Before you start

This is the **Mastodon provider** of the `social` plugin: its server implements the profile `social/social@1`.
Install `social` first, then `social-mastodon` (Catalogue, **Plugins**). The server runs in the platform; there is
nothing to host. A plugin that brings a server needs a second person's approval.

- **A Mastodon account** to publish from, on one instance. An organisation publishes from an account of its own: the
  member who looks after it connects that account, and it is then their author. One connector serves one instance;
  another instance is another connector.
- **How a member connects: an access token**, typed by each member in Tranibor, My account, Connector secrets (the
  core's member secrets, ADR 0278). The platform's OAuth consent is not used: it keeps a person connected with a
  refresh token, and Mastodon issues none. A token the member creates in their own account, with three scopes, is
  Mastodon's way for an application to act for one account, and is revoked there, alone.
- What the server does: it publishes a public status as the member's account, reads a status, its replies and its
  figures, and deletes a status, each publication and deletion approved by a person in Tranibor first. It favourites,
  replies, boosts, follows and sends nothing.
- This procedure is written from Mastodon's documentation and the plugin's fake instance; it has not yet been run end
  to end against a Mastodon instance.

## At Mastodon

1. **Sign in** to the account the organisation publishes from, on its instance.
2. **Create an application.** Preferences, **Development**, **New application**: name it `tranibor`, leave the
   redirect URI as it is, and keep **only** the scopes `read:accounts`, `read:statuses` and `write:statuses` (untick
   the broad `read`, `write` and `follow`). Submit.
3. **Copy its access token** ("Your access token") and give it to the member who will connect the account, through
   your secret manager, never by mail or chat. Deleting the application at Mastodon revokes the token at once.

## Permissions

- **As each member, never as the platform.** Every call carries the member's token and nothing else, to the configured
  instance only. The server stores nothing.
- **Every publication and every deletion waits for a person's approval** (`human_approval: true`), a floor an
  organisation can raise and never lower. A status is always public.
- **Idempotence.** The platform's `action_key` is sent as the status's `Idempotency-Key`, which Mastodon honours for an
  hour, and the server remembers it while it runs: a replay publishes nothing. A replay more than an hour later, after
  a restart of the server, can publish twice; delete the duplicate.
- **Length** is the instance's own (500 characters on most), a link counting as the instance counts it (23). A `link`
  is written at the end of the text when the text does not hold it; Mastodon builds its card from the page's own
  metadata, so its `title` is not sent.
- **Figures.** Mastodon counts favourites, replies and boosts; it counts no impression and no click, which stay null.

## In Tranibor

1. **Network bounds.** Allow the instance's host (for example `mastodon.social`) in the organisation's network bounds.
2. **Configure the connector.** The plugin's install created the connector `social-mastodon`. Set its configuration
   (Connectors, `social-mastodon`):

   ```yaml
   instance_url: https://mastodon.social
   entity: <the organisation's name>
   ```

3. **Bind it.** An assistant or a workflow that publishes binds its need of the `social/social@1` profile to this
   connector. Its tools are `<need>__list_authors`, `<need>__publish_post` and the others of the profile. A scheduled
   run reaches it only under a member's delegation: there is no organisation account to fall back on.
4. **Each member who publishes** types, once, in `{{public_url}}/account#connector-secrets`, next to
   `social-mastodon`, their **Mastodon access token**. Until they do, a call for them is refused before it leaves
   (`member_secret_missing`).

## Test it

1. As a member who typed their token, ask for the authors you may publish as: `list_authors` lists the account.
2. Ask for a short status with a link to an article of the organisation's site. Tranibor shows the approval with the
   exact text; approve it. The status is on the account, with the page's card.
3. Replay the same action within the hour: nothing new appears (`created: false`).
4. Ask for the status's figures and replies.
5. Undo it: the compensation `delete_post` asks for approval, then the status is gone.
6. Delete the application at Mastodon: the next call answers `identity_unavailable`.

## When it fails

- **`member_secret_missing`**: the member has not typed their access token in My account.
- **`identity_unavailable`**: the instance refused the token (revoked, or the application deleted). The member creates
  a new one and types it again.
- **`refused: forbidden`**: the token lacks a scope; recreate it with `read:accounts`, `read:statuses` and
  `write:statuses`.
- **`refused: not_an_author`**: the status's or the publication's author is not the member's account.
- **`refused: too_long`**: longer than the instance allows; shorten the text.
- **`rate_limited`**: the instance asked to wait (Mastodon limits posts per account), or the server's
  `daily_post_limit` is reached. Never retry at once.
