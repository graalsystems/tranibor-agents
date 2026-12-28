---
id: connector.mcp.social-linkedin
title: Connect LinkedIn, as each person
applies_to: {connector: mcp/social-linkedin}
audience: org_admin
version: 3
reviewed: 2026-12-29
vendor_docs:
  - {title: "Share on LinkedIn", url: "https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/share-on-linkedin"}
  - {title: "Sign In with LinkedIn using OpenID Connect", url: "https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2"}
  - {title: "Authorization Code Flow (3-legged OAuth)", url: "https://learn.microsoft.com/en-us/linkedin/shared/authentication/authorization-code-flow"}
  - {title: "Programmatic refresh tokens", url: "https://learn.microsoft.com/en-us/linkedin/shared/authentication/programmatic-refresh-tokens"}
  - {title: "Posts API", url: "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api"}
  - {title: "Images API", url: "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/images-api"}
  - {title: "Documents API", url: "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/documents-api"}
  - {title: "Videos API", url: "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/videos-api"}
  - {title: "Organization access control by role", url: "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/organizations/organization-access-control-by-role"}
  - {title: "Little text format", url: "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/little-text-format"}
  - {title: "LinkedIn Marketing API versioning", url: "https://learn.microsoft.com/en-us/linkedin/marketing/versioning"}
egress: ["api.linkedin.com", "www.linkedin.com"]
values: ["api_url", "public_url", "org"]
fields:
  identity_modes: "[user_consent]: each person connects their own LinkedIn account; the server has no identity of its own"
  user_consent: "LinkedIn's authorization, token and revocation endpoints, the application's client id, the client secret's reference, the scopes, and `pkce: false`"
  api_version: "optional: LinkedIn's API version, YYYYMM; move it when LinkedIn announces the end of the one in use"
  daily_post_limit: "optional: the most posts the server publishes in one UTC day (10 by default)"
  instance: "optional: the name get_provider reports (linkedin by default)"
  entity: "optional: the organisation this instance publishes for"
---

## Before you start

This is the **LinkedIn provider** of the `social` plugin: its server implements the profile `social/social@1`. Install
`social` first, then `social-linkedin` (Catalogue, **Plugins**). The server runs in the platform; there is nothing to
host. A plugin that brings a server needs a second person's approval.

- **Two ways in.** A person publishes **as themselves** with an ordinary application, whose two products LinkedIn gives
  at once. Publishing **as the organisation's page** also needs the **Community Management API** product, which LinkedIn
  reviews in days to weeks. Start with the first; the second changes only the scopes.
- **A LinkedIn page** for the organisation: LinkedIn asks for one when an application is created, and a super admin of
  the page verifies the application.
- **A person connects again every 60 days.** LinkedIn renews the connection of approved partners only. Tranibor keeps
  the token it gives until its end, then asks the person to connect again (core 0.34.9 or later).
- **An administrator of the organisation** in Tranibor: they type the application's client secret once.
- What the server does: it publishes as the person or as a page they administer, reads a page's posts, comments and
  figures, and deletes a post, each publication and deletion approved by a person in Tranibor first. It likes, comments,
  follows and sends nothing: LinkedIn forbids automated engagement and sanctions the account.
- This procedure is written from LinkedIn's documentation and the plugin's fake network; it has not yet been run end to
  end against LinkedIn.

## At LinkedIn

1. **Create the application.** At the LinkedIn Developer Portal (https://www.linkedin.com/developers/apps, **Create
   app**): its name, the organisation's page as the app's company page, a privacy policy address and a logo. Then, on
   the **Settings** tab, **Verify** the application for the page: a super admin of the page approves it.
2. **Add two products.** **Products** tab: **Share on LinkedIn**, then **Sign In with LinkedIn using OpenID Connect**.
   Both are granted at once.
3. **The redirect address.** **Auth** tab, **Authorized redirect URLs for your app**: add exactly
   `{{api_url}}/api/v1/me/connected-accounts/callback`.
4. **Copy two values** from the **Auth** tab: the **Client ID**, and the **Primary Client Secret**, which is typed once in
   Tranibor and never sent by mail or chat.
5. **Check the scopes** listed under **OAuth 2.0 scopes**: `openid`, `profile` and `w_member_social`. A scope LinkedIn
   does not list for the application is refused at sign-in.
6. **For the page, later.** Request the **Community Management API** product and fill LinkedIn's access form. LinkedIn asks
   for an application dedicated to this product: create a second one the same way. Once it is granted, put its client id,
   its secret and the page's scopes on the connector; each person then connects again.

## Permissions

- **As each person, never as the platform.** Tranibor reaches LinkedIn with the token of the person who asks; LinkedIn
  decides what they may publish as. `openid` and `profile` (or `r_basicprofile` with the Community Management API) say
  who they are; `w_member_social` publishes as them; `w_organization_social` publishes on a page where they are an
  administrator or a content administrator;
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
- **Images, a carousel or a video.** `publish_media_post` publishes 1 to 20 images (PNG, JPEG, GIF), or one PDF shown
  as a carousel of its pages, or one MP4 video, at most 32 MiB in all. The file is an output of the workflow: the
  approver sees it on the action's page, and that version is the one that leaves. It needs a core that carries files
  in an action (core ADR 0397). The tool is this provider's own: a workflow that uses it names this connector.
- **A carousel and an ordinary application.** LinkedIn's pages do not say whether an application with "Share on
  LinkedIn" alone may send a PDF. The server tries; when LinkedIn refuses, it answers `not_supported` and publishes
  nothing: send the pages as images, which LinkedIn documents for such an application.
- **No PKCE.** LinkedIn answers `invalid_client` to a web application that sends a PKCE verifier with its secret, so
  `pkce` is `false`: the client secret and the signed state protect the sign-in.
- The client secret stays with the platform, which redeems each person's code and keeps their token sealed; the server
  never receives it, and stores nothing.

## In Tranibor

1. **Open the network.** In the organisation's network settings, allow `www.linkedin.com` and `api.linkedin.com`.
2. **Set the connector up.** The plugin's install created the connector `social-linkedin`. In Connectors,
   `social-linkedin`, **Edit settings**: type the **client id** and save. The addresses, the scopes and `pkce` are
   already filled in. The settings then list `oauth client secret` as not set: type the **Primary Client Secret** there.
   The same configuration, for `PATCH {{api_url}}/api/v1/orgs/{{org}}/connectors/social-linkedin`:

   ```yaml
   identity_modes: [user_consent]
   user_consent:
     authorization_endpoint: https://www.linkedin.com/oauth/v2/authorization
     token_endpoint: https://www.linkedin.com/oauth/v2/accessToken
     revocation_endpoint: https://www.linkedin.com/oauth/v2/revoke
     client_id: <client id>
     client_secret_ref: store:connector/social-linkedin/oauth_client_secret
     scopes: [openid, profile, w_member_social]
     pkce: false
   entity: <the organisation's name>
   ```

   With the Community Management API, the scopes are `[r_basicprofile, w_member_social, w_organization_social,
   r_organization_social, rw_organization_admin]`. The server's schema refuses another mode, other endpoints and any
   other scope.
3. **Bind it.** An assistant or a workflow that publishes binds its need of the `social/social@1` profile to this
   connector with the `user_consent` identity. Its tools are `<need>__list_authors`, `<need>__publish_post` and the
   others of the profile. A post over a file goes from a workflow's action, for example:

   ```yaml
   action:
     kind: content.publish
     title: "Publish the carousel on LinkedIn"
     params: { author: "{{ fields.author }}", text: "{{ outputs.post }}", deck: "{{ outputs.carousel }}" }
     effects:
       - effect: connector.call
         with:
           connector: social-linkedin
           operation: publish_media_post
           arguments:
             author_id: "{{ params.author }}"
             text: "{{ params.text }}"
             media: [{ file: "{{ params.deck }}", title: "Five questions" }]
   ```
4. **Each person who publishes connects their account** once, at `{{public_url}}/me/connected-accounts`: **Connect**
   next to `social-linkedin`, then LinkedIn's sign-in. Until they do, a tool answers `account_not_connected` with that
   page's address.

## Test it

1. As a person who connected their account, ask for the authors you may publish as: `list_authors` lists you, and the
   organisation's page once the Community Management API is granted.
2. Ask for a short post as yourself (or on the page) with a link to an article of the organisation's site. Tranibor
   shows the approval with the exact text and link; approve it. The post is on LinkedIn, and its `post_id` is in the
   result.
3. Ask for the same post again with the same action (a replay): nothing new appears (`created: false`).
4. For a post on the page, ask for its figures and comments: they come back, a stranger's comment as data.
5. Undo it: the compensation `delete_post` asks for approval, then the post is gone.
6. Disconnect your account at `{{public_url}}/me/connected-accounts`: the next call answers `account_not_connected` and
   nothing reaches LinkedIn.

## When it fails

- **"the source sent no refresh token"** when a person connects: the core is older than 0.34.9. Update it.
- **`invalid_client`** when a person connects: the client secret is not the application's current one, or `pkce` is not
  `false` on the connector.
- **`account_not_connected`**: the person has not connected their account, or disconnected it, the connector's
  consent settings changed since they connected, or the 60 days are over: they connect again.
- **`identity_unavailable`**: no person's token came with the call (the need is not bound `user_consent`), or LinkedIn
  refused it: expired or revoked. The person connects again.
- **`refused: not_an_author`**: the person is not an administrator or a content administrator of that page on
  LinkedIn. A super admin of the page gives them the role.
- **`refused: forbidden`**: the application lacks the scope the call needs; check the **Auth** tab and the connector's
  `scopes`.
- **`refused: rejected` with `VERSION_...`**: LinkedIn ended the API version in use; set `api_version` to a current one.
- **`not_supported` for a PDF**: LinkedIn refuses documents to this application. Nothing was published; send the pages
  as images, or use an application with the Community Management API.
- **`refused: media_rejected`**: LinkedIn could not read the file (a damaged video, an image over 36 million pixels).
  Nothing was published.
- **`backend_error: LinkedIn is still reading`**: a long video takes more than 90 seconds to prepare. Nothing was
  published; propose the action again.
- **`rate_limited`**: LinkedIn asked to wait, or the server's `daily_post_limit` is reached. Never retry at once: a
  burst after LinkedIn's 429 is what restricts an account.
- **The sign-in page answers "redirect_uri does not match"**: the address on the **Auth** tab is not exactly
  `{{api_url}}/api/v1/me/connected-accounts/callback`.
