---
id: connector.mcp.social-x
title: Connect X, as each person
applies_to: {connector: mcp/social-x}
audience: org_admin
version: 1
reviewed: 2026-12-24
vendor_docs:
  - {title: "Getting access", url: "https://docs.x.com/x-api/getting-started/getting-access"}
  - {title: "Developer apps", url: "https://docs.x.com/fundamentals/developer-apps"}
  - {title: "OAuth 2.0 Authorization Code Flow with PKCE", url: "https://docs.x.com/fundamentals/authentication/oauth-2-0/authorization-code"}
  - {title: "Pricing", url: "https://docs.x.com/x-api/getting-started/pricing"}
  - {title: "Create a post", url: "https://docs.x.com/x-api/posts/create-post"}
  - {title: "Counting characters", url: "https://docs.x.com/fundamentals/counting-characters"}
  - {title: "Rate limits", url: "https://docs.x.com/x-api/fundamentals/rate-limits"}
  - {title: "Developer guidelines", url: "https://docs.x.com/developer-guidelines"}
egress: ["api.x.com", "x.com"]
values: ["api_url", "public_url", "org"]
fields:
  identity_modes: "[user_consent]: each person connects the X account they publish from; the server has no identity of its own"
  user_consent: "X's authorization, token and revocation endpoints, the app's OAuth 2.0 Client ID, the scopes; no client secret"
  max_length: "optional: the longest post, in X's weighted characters (280 by default); raise it only when every account connected has X Premium"
  daily_post_limit: "optional: the most posts the server publishes in one UTC day (10 by default)"
  instance: "optional: the name get_provider reports (x by default)"
  entity: "optional: the organisation this instance publishes for"
---

## Before you start

This is the **X provider** of the `social` plugin: its server implements the profile `social/social@1`. Install
`social` first, then `social-x` (Catalogue, **Plugins**). The server runs in the platform; there is nothing to host. A
plugin that brings a server needs a second person's approval.

- **The X account the organisation publishes from**, and the person who signs in to it. X has no page that several
  people administer: a person publishes as the account they connect, and as no other.
- **An X developer account and an app**, created at https://console.x.com by someone who accepts X's Developer
  Agreement for the organisation.
- **Credits.** X bills each call: credits are bought in advance in the console.
  In December 2026 a post costs 0.015 USD, or **0.200 USD when it holds a link**, a deletion 0.010 USD, a post read
  0.005 USD and a user read 0.010 USD; look at X's pricing page for today's prices. Without credit every call answers
  `refused: no_credit`.
- **A platform administrator** of this Tranibor deployment, only if the organisation's network bounds do not already
  allow `x.com` and `api.x.com`. There is no secret to store.
- What the server does: it publishes as the connected account, reads a post, its direct replies and its figures, and
  deletes a post of that account, each publication and deletion approved by a person in Tranibor first. It likes,
  replies, reposts, follows and sends nothing.
- This procedure is written from X's documentation and the plugin's fake network; it has not yet been run end to end
  against X.

## At X

1. **Open the developer account.** Sign in at https://console.x.com, accept the Developer Agreement and fill the
   profile.
2. **Create the app.** **New App**: a name, a description and the use case (publishing the organisation's own posts,
   each approved by a person). X shows the app's name on the posts it publishes, so choose one the public may read. Use
   one app for each Tranibor deployment.
3. **Set the app's sign-in (OAuth 2.0).** Choose the type **Native App**. It is what X calls a public client: PKCE
   protects the sign-in and there is no client secret. Do not choose Web App or Automated App: X then demands a secret
   in a form Tranibor does not send, and each sign-in fails.
4. **The callback address.** Add exactly `{{api_url}}/api/v1/me/connected-accounts/callback`. X compares it to the
   last character.
5. **Copy the OAuth 2.0 Client ID.** It is not a secret. The Bearer Token and the API Key the console also shows are
   not used: do not give them to anybody.
6. **Buy credits and set a spending limit** in the console. The limit is what stops a mistake from costing more than
   you decided. Auto-recharge is your choice.
7. **Label the account** if most of its posts come from workflows: on X, the account's **Settings**, **Your account**,
   **Automation**.

## Permissions

- **As each person, never as the platform.** Tranibor reaches X with the token of the person who asks. `users.read`
  and `tweet.read` say who they are and read posts; `tweet.write` publishes and deletes; `offline.access` gives the
  refresh token that keeps them connected. The connector takes these four, and no other.
- **Every publication and every deletion waits for a person's approval** (`human_approval: true`), a floor an
  organisation can raise and never lower. The person who approves reads the exact text and link.
- **Mentions are real.** `@name` in a text notifies that account, and X forbids unsolicited mentions. `#word` is a
  hashtag, and X takes one cashtag (`$NAME`) at most in a post.
- **Length.** 280 weighted characters: a link counts 23 whatever its length, an emoji or a CJK character 2. A longer
  text is refused before X is called. An account with X Premium may write longer posts: `max_length` raises the limit
  for every account of the connector.
- **The link** is written at the end of the text when the text does not hold it. X makes the card from the page itself,
  so the link's `title` and `description` are not sent.
- **What X does not give.** The replies come from X's search, which reaches seven days back: for an older post, or one
  with more than 500 replies, `list_comments` answers `not_supported`. Replies to a reply are not listed. Link clicks
  are given for the account's own posts during 30 days, and are null otherwise. Reposts with a comment (quotes) are not
  counted among the reposts.
- **Idempotence.** The server remembers each publication's `action_key` while it runs, and before each publication it
  looks for the same text among the account's posts of the last 24 hours: a replay publishes nothing. When X's answer
  is lost it looks again, and a replay sends nothing for two minutes, the time for the post to show. It also sends X's
  `Idempotency-Key`, which X honours for some apps only. So the same text cannot be published twice in 24 hours
  through this connector.

## In Tranibor

1. **Network.** Allow `x.com` and `api.x.com` in the organisation's network bounds.
2. **Declare the consent on the connector.** The plugin's install created the connector `social-x`. Set its
   configuration (Connectors, `social-x`, or `PATCH {{api_url}}/api/v1/orgs/{{org}}/connectors/social-x` with a
   `config` body) to:

   ```yaml
   identity_modes: [user_consent]
   user_consent:
     authorization_endpoint: https://x.com/i/oauth2/authorize
     token_endpoint: https://api.x.com/2/oauth2/token
     revocation_endpoint: https://api.x.com/2/oauth2/revoke
     client_id: <OAuth 2.0 Client ID>
     scopes: [tweet.read, tweet.write, users.read, offline.access]
   entity: <the organisation's name>
   ```

   The server's schema refuses another mode, other endpoints, any other scope and a client secret.
3. **Bind it.** An assistant or a workflow that publishes binds its need of the `social/social@1` profile to this
   connector with the `user_consent` identity. Its tools are `<need>__list_authors`, `<need>__publish_post` and the
   others of the profile.
4. **Each person who publishes connects their account** once, at `{{public_url}}/me/connected-accounts`: **Connect**
   next to `social-x`, then X's sign-in. They check first which account their browser is signed in to on X: that is the
   one Tranibor will publish from. Until they do, a tool answers `account_not_connected` with that page's address.
5. **One connection per X account.** X keeps one live authorization for an account and an app. Connecting the same X
   account a second time through the same app (another person, another connector) ends the first connection.

## Test it

Each step is billed by X; use a test account if you have one.

1. As a person who connected their account, ask for the authors you may publish as: `list_authors` gives that account,
   alone.
2. Ask for a short post. Tranibor shows the approval with the exact text; approve it. The post is on the account, and
   its `post_id` is in the result.
3. Ask for the same post again with the same action (a replay): nothing new appears (`created: false`).
4. Ask for a text of more than 280 characters: `refused: too_long`, and nothing appears.
5. Ask for the post's figures and replies: they come back, a stranger's reply as data.
6. Undo it: the compensation `delete_post` asks for approval, then the post is gone.
7. Disconnect your account at `{{public_url}}/me/connected-accounts`: the next call answers `account_not_connected` and
   nothing reaches X.

## When it fails

- **X's sign-in page refuses the request**: the callback address on the app is not exactly
  `{{api_url}}/api/v1/me/connected-accounts/callback`, or the Client ID is another app's.
- **The sign-in succeeds on X and Tranibor refuses it**: the app's type is Web App or Automated App. Set it to
  **Native App**.
- **`account_not_connected`**: the person has not connected their account, or disconnected it, or the connector's
  consent settings changed since they connected.
- **`identity_unavailable`**, or a person who must connect again and again: X refused their token. X's refresh tokens
  serve once and the platform renews on each call, so several calls at the same moment for one person can lose the
  connection; so does the same X account connected twice (above). The person connects again. Do not run several
  publications in parallel for one person.
- **`refused: no_credit`**: the developer account has no credit left, or reached its spending limit. Settle it at
  https://console.x.com.
- **`refused: forbidden`**: the app lacks a scope, X restricted the account, or X refused the text itself (for example
  one it holds for a duplicate). Look at the account on X.
- **`refused: too_long` from X Premium accounts**: raise `max_length`.
- **`conflict`**: X did not answer the first attempt of this action and the post does not show yet. Nothing was sent
  again: replay it two minutes later, and look at the account.
- **`backend_error` on a publication**: whether the post is public is not known. A replay of the same action looks for
  it first; do not write a new request with a changed text before looking at the account.
- **`rate_limited`**: X asked to wait, or the server's `daily_post_limit` is reached. Never retry at once.
