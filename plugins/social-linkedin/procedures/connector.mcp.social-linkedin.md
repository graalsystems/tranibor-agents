---
id: connector.mcp.social-linkedin
title: Connect LinkedIn, as each person
applies_to: {connector: mcp/social-linkedin}
audience: org_admin
version: 1
reviewed: 2026-12-20
vendor_docs:
  - {title: "Authorization Code Flow (3-legged OAuth)", url: "https://learn.microsoft.com/en-us/linkedin/shared/authentication/authorization-code-flow"}
  - {title: "Programmatic refresh tokens", url: "https://learn.microsoft.com/en-us/linkedin/shared/authentication/programmatic-refresh-tokens"}
  - {title: "Posts API", url: "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api"}
  - {title: "Organization access control by role", url: "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/organizations/organization-access-control-by-role"}
  - {title: "Little text format", url: "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/little-text-format"}
  - {title: "LinkedIn Marketing API versioning", url: "https://learn.microsoft.com/en-us/linkedin/marketing/versioning"}
egress: ["api.linkedin.com", "www.linkedin.com"]
values: ["api_url", "public_url", "org"]
fields:
  identity_modes: "[user_consent]: each person connects their own LinkedIn account; the server has no identity of its own"
  user_consent: "LinkedIn's authorization, token and revocation endpoints, the application's client id, the client secret's reference, the scopes"
  api_version: "optional: LinkedIn's API version, YYYYMM; move it when LinkedIn announces the end of the one in use"
  daily_post_limit: "optional: the most posts the server publishes in one UTC day (10 by default)"
  instance: "optional: the name get_provider reports (linkedin by default)"
  entity: "optional: the organisation this instance publishes for"
---

## Before you start

This is the **LinkedIn provider** of the `social` plugin: its server implements the profile `social/social@1`. Install
`social` first, then `social-linkedin` (Catalogue, **Plugins**). The server runs in the platform; there is nothing to
host. A plugin that brings a server needs a second person's approval.

- **A LinkedIn page** for the organisation, and a person who is one of its super admins: they create the application
  and verify it for the page.
- **The Community Management API product** on that application, approved by LinkedIn. It is what lets a person publish
  on a page they administer, and it is also what makes LinkedIn issue a **refresh token**, which Tranibor needs to
  keep a person connected: with the self-serve "Share on LinkedIn" product alone, LinkedIn sends no refresh token and
  the connection fails with "the source sent no refresh token". LinkedIn reviews the request and asks for a dedicated
  application for this product; allow days to weeks before the first post.
- **A platform administrator** of this Tranibor deployment: the application's client secret is read from the
  deployment's environment (`env:`), which only they write.
- What the server does: it publishes as the person or as a page they administer, reads a page's posts, comments and
  figures, and deletes a post, each publication and deletion approved by a person in Tranibor first. It likes, comments,
  follows and sends nothing: LinkedIn forbids automated engagement and sanctions the account.
- This procedure is written from LinkedIn's documentation and the plugin's fake network; it has not yet been run end to
  end against LinkedIn.

## At LinkedIn

1. **Create the application.** At the LinkedIn Developer Portal (developer.linkedin.com, **My apps**, **Create app**):
   its name, the organisation's page as the app's company page, a privacy policy address and a logo. Then, on the
   **Settings** tab, **Verify** the application for the page: a super admin of the page approves it.
2. **Ask for the product.** **Products** tab: request **Community Management API** and fill LinkedIn's access form
   (who you are, what the application publishes). Wait for its approval: the **Auth** tab then lists its scopes.
3. **The redirect address.** **Auth** tab, **Authorized redirect URLs for your app**: add exactly
   `{{api_url}}/api/v1/me/connected-accounts/callback`.
4. **Copy two values** from the **Auth** tab: the **Client ID**, and the **Primary Client Secret**, which you hand to the
   platform administrator through your secret manager, never by mail or chat.
5. **Check the scopes** listed under **OAuth 2.0 scopes**: `r_basicprofile`, `w_member_social`, and for a page
   `w_organization_social`, `r_organization_social`, `rw_organization_admin`. A scope LinkedIn does not list for the
   application is refused at sign-in.

## Permissions

- **As each person, never as the platform.** Tranibor reaches LinkedIn with the token of the person who asks; LinkedIn
  decides what they may publish as. `r_basicprofile` says who they are; `w_member_social` publishes as them;
  `w_organization_social` publishes on a page where they are an administrator or a content administrator;
  `r_organization_social` reads the page's posts, comments and figures; `rw_organization_admin` lists the pages they
  administer. Without the page scopes, the person alone is an author.
- **Every publication and every deletion waits for a person's approval** (`human_approval: true`), a floor an
  organisation can raise and never lower. The person who approves reads the exact text and link that will be public.
- **What LinkedIn does not let the server read.** A member's own posts, their comments and their figures are reserved
  by LinkedIn to a few partners: for a post published as a person, `get_post`, `list_comments` and `get_post_stats`
  answer `not_supported`. A comment's author is named only when it is a page.
- **Idempotence.** LinkedIn takes no idempotency key. The server remembers each publication's `action_key` while it
  runs, and for a page it also finds a post with the same text published in the last 24 hours: a replay publishes
  nothing. For a post as a person, a replay after a restart of the server can publish twice; delete the duplicate.
- **Text.** At most 3,000 characters. `#word` becomes a LinkedIn hashtag; every other character LinkedIn reserves is
  escaped, so the post shows what was approved, and nobody can be mentioned.
- The client secret stays with the platform, which redeems each person's code and refreshes their token; the server
  never receives it, and stores nothing.

## In Tranibor

1. **The client secret (platform administrator).** Put the secret's value in the API's environment as
   `CONNECTOR_SOCIAL_LINKEDIN_CLIENT_SECRET` (from your secret manager, as for any `env:` reference of the deployment),
   and allow `www.linkedin.com` and `api.linkedin.com` in the organisation's network bounds.
2. **Declare the consent on the connector.** The plugin's install created the connector `social-linkedin`. Set its
   configuration (Connectors, `social-linkedin`, or `PATCH {{api_url}}/api/v1/orgs/{{org}}/connectors/social-linkedin`
   with a `config` body) to:

   ```yaml
   identity_modes: [user_consent]
   user_consent:
     authorization_endpoint: https://www.linkedin.com/oauth/v2/authorization
     token_endpoint: https://www.linkedin.com/oauth/v2/accessToken
     revocation_endpoint: https://www.linkedin.com/oauth/v2/revoke
     client_id: <client id>
     client_secret_ref: env:CONNECTOR_SOCIAL_LINKEDIN_CLIENT_SECRET
     scopes: [r_basicprofile, w_member_social, w_organization_social, r_organization_social, rw_organization_admin]
   entity: <the organisation's name>
   ```

   The server's schema refuses another mode, other endpoints and any other scope.
3. **Bind it.** An assistant or a workflow that publishes binds its need of the `social/social@1` profile to this
   connector with the `user_consent` identity. Its tools are `<need>__list_authors`, `<need>__publish_post` and the
   others of the profile.
4. **Each person who publishes connects their account** once, at `{{public_url}}/me/connected-accounts`: **Connect**
   next to `social-linkedin`, then LinkedIn's sign-in. Until they do, a tool answers `account_not_connected` with that
   page's address.

## Test it

1. As a person who connected their account, ask for the authors you may publish as: `list_authors` lists you, then the
   organisation's page.
2. Ask for a short post on the page with a link to an article of the organisation's site. Tranibor shows the approval
   with the exact text and link; approve it. The post is on the page, and its `post_id` is in the result.
3. Ask for the same post again with the same action (a replay): nothing new appears on the page (`created: false`).
4. Ask for the post's figures and comments: they come back, a stranger's comment as data.
5. Undo it: the compensation `delete_post` asks for approval, then the post is gone.
6. Disconnect your account at `{{public_url}}/me/connected-accounts`: the next call answers `account_not_connected` and
   nothing reaches LinkedIn.

## When it fails

- **"the source sent no refresh token"** when a person connects: the application does not have the Community
  Management API product yet. Wait for LinkedIn's approval; nothing else replaces it.
- **`account_not_connected`**: the person has not connected their account, or disconnected it, or the connector's
  consent settings changed since they connected.
- **`identity_unavailable`**: no person's token came with the call (the need is not bound `user_consent`), or LinkedIn
  refused it: expired or revoked. The person connects again.
- **`refused: not_an_author`**: the person is not an administrator or a content administrator of that page on
  LinkedIn. A super admin of the page gives them the role.
- **`refused: forbidden`**: the application lacks the scope the call needs; check the **Auth** tab and the connector's
  `scopes`.
- **`refused: rejected` with `VERSION_...`**: LinkedIn ended the API version in use; set `api_version` to a current one.
- **`rate_limited`**: LinkedIn asked to wait, or the server's `daily_post_limit` is reached. Never retry at once: a
  burst after LinkedIn's 429 is what restricts an account.
- **The sign-in page answers "redirect_uri does not match"**: the address on the **Auth** tab is not exactly
  `{{api_url}}/api/v1/me/connected-accounts/callback`.
