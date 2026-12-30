---
id: connector.mcp.social-youtube
title: Connect YouTube, as each person
applies_to: {connector: mcp/social-youtube}
audience: org_admin
version: 1
reviewed: 2026-12-30
vendor_docs:
  - {title: "Google Cloud console", url: "https://console.cloud.google.com/"}
  - {title: "Videos: insert", url: "https://developers.google.com/youtube/v3/docs/videos/insert"}
  - {title: "Resumable uploads", url: "https://developers.google.com/youtube/v3/guides/using_resumable_upload_protocol"}
  - {title: "Quota costs", url: "https://developers.google.com/youtube/v3/determine_quota_cost"}
  - {title: "Revision history", url: "https://developers.google.com/youtube/v3/revision_history"}
  - {title: "OAuth 2.0 and refresh tokens", url: "https://developers.google.com/identity/protocols/oauth2"}
  - {title: "OAuth 2.0 for web server applications", url: "https://developers.google.com/identity/protocols/oauth2/web-server"}
egress: ["www.googleapis.com", "youtube.googleapis.com", "accounts.google.com", "oauth2.googleapis.com"]
values: ["api_url", "public_url", "org"]
fields:
  identity_modes: "[user_consent]: each person connects their own Google account; the server has no identity of its own"
  user_consent: "Google's authorization, token and revocation endpoints, the application's client id, the client secret's reference and the scope"
  category_id: "optional: the YouTube category of every video (22, People & Blogs, by default; 28 is Science & Technology)"
  daily_post_limit: "optional: the most videos the server publishes in one UTC day (5 by default)"
  instance: "optional: the name get_provider reports (youtube by default)"
  entity: "optional: the organisation this instance publishes for"
---

## Before you start

This is the **YouTube provider** of the `social` plugin: its server implements the profile `social/social@1`. Install
`social` first, then `social-youtube` (Catalogue, **Plugins**). The server runs in the platform; there is nothing to
host.

It publishes a video with the consent of the person who asks, on a channel of their Google account. Two things are needed:
a Google application, created once by an administrator, and each person's sign-in, with a Google account that has a
YouTube channel.

## At Google

1. **Create a project** in the [Google Cloud console](https://console.cloud.google.com/), and enable the
   **YouTube Data API v3** in it (**APIs & Services**, **Library**).
2. **Describe the application** (**Google Auth Platform**, **Branding**, then **Audience**). When everyone who publishes is
   in the same Google Workspace as the project, choose **Internal**. Otherwise choose **External**.
3. **An External application must be published.** While it is in **Testing**, Google ends each person's connection after
   7 days. Press **Publish app**. Until Google has verified it, each person sees a warning at sign-in, and Google limits
   how many people may connect.
4. **Add the scope** (**Data Access**): `https://www.googleapis.com/auth/youtube.force-ssl`.
5. **Create the client** (**Clients**, **Create client**, type **Web application**). Its authorized redirect URI is exactly:

   ```text
   {{api_url}}/api/v1/me/connected-accounts/callback
   ```

6. **Copy two values**: the **Client ID** and the **Client secret**. The secret is typed once in Tranibor and never sent by
   mail or chat.

## Permissions

- **One scope, wider than publishing.** `youtube.force-ssl` lets the application see, edit and delete the channel's videos
  and comments. The narrower `youtube.upload` can publish but cannot delete, so a publication could not be undone. This
  server has a tool to publish and one to delete, both approved by a person, and none that edits, likes or comments.
- **Every publication and every deletion waits for a person's approval** (`human_approval: true`), a floor an organisation
  can raise and never lower. The person who approves watches the exact video and reads its title and description.
- **Public by default.** `privacy` may say `unlisted` or `private`. A channel's own settings may keep a new video private:
  the result's `privacy` says what YouTube really did.
- **A deletion is for good.** YouTube keeps no copy: the same video published again has another address and no views.
- **Idempotence.** YouTube takes no idempotency key. The server remembers what it published while it runs, and finds on the
  channel a video of the last 24 hours with the same title and description: a replay publishes nothing.
- **Limits.** One MP4 of at most 32 MiB; a title of 100 characters; a description of 5,000. YouTube gives a project 100
  uploads a day.
- **Not served**: thumbnails, subtitles, playlists, replies to comments, and community posts, which YouTube's API does not
  write.
- The client secret stays with the platform, which redeems each person's code and keeps their token sealed; the server
  never receives it, and stores nothing.

## In Tranibor

1. **Open the network.** In the organisation's network settings, allow `www.googleapis.com`, `youtube.googleapis.com`,
   `accounts.google.com` and `oauth2.googleapis.com`.
2. **Set the connector up.** The plugin's install created the connector `social-youtube`. In Connectors, `social-youtube`,
   **Edit settings**: type the **client id** and save. The addresses and the scope are already filled in. The settings then
   list `oauth client secret` as not set: type the **Client secret** there. The same configuration, for
   `PATCH {{api_url}}/api/v1/orgs/{{org}}/connectors/social-youtube`:

   ```yaml
   identity_modes: [user_consent]
   user_consent:
     authorization_endpoint: https://accounts.google.com/o/oauth2/v2/auth?access_type=offline&prompt=consent
     token_endpoint: https://oauth2.googleapis.com/token
     revocation_endpoint: https://oauth2.googleapis.com/revoke
     client_id: <client id>
     client_secret_ref: store:connector/social-youtube/oauth_client_secret
     scopes: ["https://www.googleapis.com/auth/youtube.force-ssl"]
   entity: <the organisation's name>
   ```

   The two words at the end of the first address ask Google for a connection that lasts. The server's schema refuses the
   address without them, other endpoints and any other scope.
3. **Bind it.** A video goes from a workflow's action, for example:

   ```yaml
   action:
     kind: content.publish
     title: "Publish the video on YouTube"
     params: { channel: "{{ fields.channel }}", title: "{{ fields.title }}", text: "{{ outputs.post }}", film: "{{ outputs.video }}" }
     effects:
       - effect: connector.call
         with:
           connector: social-youtube
           operation: publish_video
           arguments:
             author_id: "{{ params.channel }}"
             title: "{{ params.title }}"
             description: "{{ params.text }}"
             video: "{{ params.film }}"
   ```
4. **Each person who publishes connects their account** once, at `{{public_url}}/me/connected-accounts`: **Connect** next to
   `social-youtube`, then Google's sign-in. An account with several channels asks which one.

## Test it

1. As a person who connected their account, ask for the channels you may publish on: `list_authors` lists yours.
2. Publish a short video with `privacy: private`. Tranibor shows the approval with the video, its title and its text;
   approve it. The video is in YouTube Studio, seen by you alone, and its `post_id` is in the result.
3. Ask for the same publication again: nothing new appears (`created: false`).
4. Undo it: the compensation `delete_post` asks for approval, then the video is gone.
5. Disconnect your account at `{{public_url}}/me/connected-accounts`: the next call answers `account_not_connected`.

## When it fails

- **`redirect_uri_mismatch`** at sign-in: the client's redirect URI is not exactly
  `{{api_url}}/api/v1/me/connected-accounts/callback`.
- **`access_denied`** at sign-in: the application is in Testing and the person is not one of its test users, or Internal and
  they are outside the Workspace.
- **The connection ends after 7 days**: the application is External and still in Testing. Publish it, then connect again.
- **`account_not_connected`**: the person has not connected their account, disconnected it, or the connector's consent
  settings changed since: they connect again.
- **`identity_unavailable`**: Google refused the person's token: they connect again.
- **`refused: no_channel`**: the Google account has no YouTube channel.
- **`refused: not_an_author`**: the channel is not one of the account that was connected.
- **`refused: forbidden`**: the YouTube Data API v3 is not enabled in the Google project, or the scope was not granted.
- **`refused: media_rejected`**: YouTube could not read the video, or refused it (a copy of another one, for example). It was
  deleted; the reason is in the message.
- **`not_supported`**: a text alone; YouTube's API publishes videos only.
- **`rate_limited`**: the project's quota or the channel's daily limit is used up, or the server's `daily_post_limit` is
  reached. Try again the next day.
- **`backend_error: YouTube did not confirm the video`**: look at the channel in YouTube Studio before publishing it again.
