---
id: connector.mcp.social-bluesky
title: Connect Bluesky, as each member
applies_to: {connector: mcp/social-bluesky}
audience: org_admin
version: 1
reviewed: 2026-12-20
vendor_docs:
  - {title: "Creating a post", url: "https://docs.bsky.app/docs/advanced-guides/posts"}
  - {title: "Links, mentions and rich text", url: "https://docs.bsky.app/docs/advanced-guides/post-richtext"}
  - {title: "Rate limits", url: "https://docs.bsky.app/docs/advanced-guides/rate-limits"}
  - {title: "Record keys", url: "https://atproto.com/specs/record-key"}
egress: ["bsky.social"]
values: ["public_url", "org"]
fields:
  pds_url: "where the members' accounts are hosted: https://bsky.social for Bluesky's own hosting, else your own PDS"
  daily_post_limit: "optional: the most posts the server publishes in one UTC day (10 by default)"
  instance: "optional: the name get_provider reports (bluesky by default)"
  entity: "optional: the organisation this instance publishes for"
---

## Before you start

This is the **Bluesky provider** of the `social` plugin: its server implements the profile `social/social@1`. Install
`social` first, then `social-bluesky` (Catalogue, **Plugins**). The server runs in the platform; there is nothing to
host. A plugin that brings a server needs a second person's approval.

- **A Bluesky account** to publish from. An organisation publishes from an account of its own (its handle, for
  example its domain): the member who looks after it connects that account, and it is then their author. A member
  can also connect their own account.
- **How a member connects: a handle and an app password**, typed by each member in Tranibor, My account, Connector
  secrets (the core's member secrets, ADR 0278). Bluesky's OAuth is not used: it binds every token to a key the client
  holds (DPoP) and starts with a pushed authorization request, which the platform's consent flow does not do. An app
  password is what Bluesky offers an application acting for an account: it is revoked on its own, and it cannot change
  the account's password, e-mail or app passwords. The server refuses anything that is not shaped like one, so an
  account's own password is never sent.
- What the server does: it publishes as the member's account, reads a post, its replies and its figures, and deletes
  a post, each publication and deletion approved by a person in Tranibor first. It likes, replies, follows and sends
  nothing.
- This procedure is written from Bluesky's documentation and the plugin's fake network; it has not yet been run end to
  end against Bluesky.

## At Bluesky

1. **Sign in** to the account the organisation publishes from, at bsky.app.
2. **Create an app password.** Settings, Privacy and security, **App passwords**, **Add App Password**: name it
   `tranibor`, leave **Allow access to your direct messages** off. Copy it once (xxxx-xxxx-xxxx-xxxx).
3. **Give it to the member** who will connect the account, through your secret manager, never by mail or chat. One
   app password per member and per account: revoking one cuts that member alone.

## Permissions

- **As each member, never as the platform.** Every call carries the member's handle and app password and nothing
  else; the server opens a session with them and keeps the session in memory, for at most an hour (Bluesky limits how
  often an account may sign in). The app password itself is never stored by the server.
- **Every publication and every deletion waits for a person's approval** (`human_approval: true`), a floor an
  organisation can raise and never lower.
- **Idempotence is Bluesky's own.** A post's record key is derived from the platform's `action_key`, and an account
  holds one record per key: a replay finds the post and publishes nothing, after any restart.
- **Text.** At most 300 characters as Bluesky counts them (an emoji is one). Links and `#word` hashtags are made
  clickable; nobody can be mentioned. A `link` is shown as a card, which needs a `title`.
- **Figures.** Bluesky counts likes, reposts and replies; it counts no impression and no click, which stay null.
- The only host the server reaches is the configured `pds_url`.

## In Tranibor

1. **Network bounds.** Allow the host of `pds_url` (`bsky.social` for Bluesky's own hosting) in the organisation's
   network bounds.
2. **Configure the connector.** The plugin's install created the connector `social-bluesky`. Set its configuration
   (Connectors, `social-bluesky`):

   ```yaml
   pds_url: https://bsky.social
   entity: <the organisation's name>
   ```

3. **Bind it.** An assistant or a workflow that publishes binds its need of the `social/social@1` profile to this
   connector. Its tools are `<need>__list_authors`, `<need>__publish_post` and the others of the profile. A scheduled
   run reaches it only under a member's delegation: there is no organisation account to fall back on.
4. **Each member who publishes** types, once, in `{{public_url}}/account#connector-secrets`, next to `social-bluesky`:
   the account's **Bluesky handle** and its **Bluesky app password**. Until they do, a call for them is refused
   before it leaves (`member_secret_missing`).

## Test it

1. As a member who typed their secrets, ask for the authors you may publish as: `list_authors` lists the account.
2. Ask for a short post with a link card to an article of the organisation's site. Tranibor shows the approval with
   the exact text and link; approve it. The post is on the account, its link and hashtags clickable.
3. Replay the same action: nothing new appears (`created: false`).
4. Ask for the post's figures and replies.
5. Undo it: the compensation `delete_post` asks for approval, then the post is gone.
6. Revoke the app password at Bluesky: the next call answers `identity_unavailable`.

## When it fails

- **`member_secret_missing`**: the member has not typed their handle and app password in My account.
- **`identity_unavailable`**: Bluesky refused the handle and app password (revoked, mistyped), or what was typed is
  not an app password. The member creates a new one and types it again.
- **`refused: not_an_author`**: the post's or the publication's author is not the member's account.
- **`refused: too_long`**: more than 300 characters; shorten the text.
- **`conflict`**: the same action already published a different text; a new action is needed.
- **`rate_limited`**: Bluesky asked to wait (it limits sign-ins and writes per account), or the server's
  `daily_post_limit` is reached. Never retry at once.
