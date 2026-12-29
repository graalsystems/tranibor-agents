---
id: connector.mcp.social-instagram
title: Connect Instagram, as each member
applies_to: {connector: mcp/social-instagram}
audience: org_admin
version: 1
reviewed: 2026-12-29
vendor_docs:
  - {title: "Instagram API with Instagram Login: get started", url: "https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/get-started"}
  - {title: "Content publishing", url: "https://developers.facebook.com/docs/instagram-platform/content-publishing"}
  - {title: "IG Media", url: "https://developers.facebook.com/docs/instagram-platform/reference/instagram-media"}
  - {title: "Media insights", url: "https://developers.facebook.com/docs/instagram-platform/reference/instagram-media/insights"}
  - {title: "Refresh an access token", url: "https://developers.facebook.com/docs/instagram-platform/reference/refresh_access_token"}
egress: ["graph.instagram.com"]
values: ["public_url", "org"]
fields:
  api_url: "always https://graph.instagram.com"
  media_endpoint: "the S3-compatible store a post's files wait in, reachable from the internet"
  media_bucket: "a private bucket for this use alone, whose objects expire after one day"
  media_region: "optional: the bucket's region, as the store names it (us-east-1 by default)"
  media_access_key: "the access key of an identity limited to this bucket"
  media_secret_key: "the secret of that access key"
  api_version: "optional: the version of Meta's Graph API; move it when Meta announces the end of the one in use"
  daily_post_limit: "optional: the most posts the server publishes in one UTC day (10 by default)"
  instance: "optional: the name get_provider reports (instagram by default)"
  entity: "optional: the organisation this instance publishes for"
---

## Before you start

This is the **Instagram provider** of the `social` plugin: its server implements the profile `social/social@1`. Install
`social` first, then `social-instagram` (Catalogue, **Plugins**). The server runs in the platform; there is nothing to
host. A plugin that brings a server needs a second person's approval.

- **A professional account** on Instagram (Business or Creator). A personal account cannot be used: switch it in the
  application, **Settings**, **Account type and tools**.
- **A bucket** on an S3-compatible store that answers on the internet. Instagram takes no file: it fetches each one at an
  address. The bucket stays private; Instagram gets an address signed for one hour.
- **What it cannot do.** Instagram has no post of a text alone, and its API deletes nothing for an application of this
  kind: a person deletes a post in the Instagram application. Read the approval with that in mind.
- **A member gives a new token every 60 days.** Meta's dashboard generates it in a click.
- This procedure is written from Meta's documentation and the plugin's fake network; it has not yet been run end to end
  against Instagram.

## At Meta

### The application and the token

1. **Create the application** at https://developers.facebook.com/apps, for the use case that manages messages and
   content on Instagram. It may stay in development: it serves an account of yours, so Meta reviews nothing.
2. **Open Instagram, API setup with Instagram login.** Add the permissions `instagram_business_basic` and
   `instagram_business_content_publish`. For the comments and the views, add `instagram_business_manage_comments` and
   `instagram_business_manage_insights`.
3. **Add the account**, and accept the invitation from the account itself if Meta sends one.
4. **Generate token**, next to the account. Meta shows it once and it lasts 60 days. The member who looks after the
   account does this themself, or receives it through your secret manager, never by mail or chat.

### The bucket

1. **Create a bucket** for this use alone, with no public access.
2. **Make its objects expire after one day** (a lifecycle rule). The server deletes each file itself; the rule removes
   what an interruption left.
3. **Create an identity** that may put, get and delete objects in this bucket and do nothing else. Keep its access key and
   its secret.

## Permissions

- **As each member, never as the platform.** Every call to Instagram carries the member's token and nothing else. The
  server stores no token.
- **Every publication waits for a person's approval** (`human_approval: true`), a floor an organisation can raise and
  never lower. The person who approves sees the files and the caption that will be public.
- **Idempotence.** The server remembers each publication while it runs, and asks Instagram what became of one whose
  answer was lost: a replay publishes nothing. A replay after a restart of the server can publish twice.
- **Limits.** 2,200 characters, 30 hashtags and 20 mentions in a caption; images from 4:5 to 1.91:1, 8 MB each; a reel of
  3 seconds to 15 minutes. One call carries 32 MB of files at most.
- **Figures.** Views stand for impressions; Instagram gives no click and no repost, which stay null.

## In Tranibor

1. **Network bounds.** Allow `graph.instagram.com` and the store's host in the organisation's network bounds.
2. **Configure the connector** (Connectors, `social-instagram`):

   ```yaml
   api_url: https://graph.instagram.com
   media_endpoint: https://s3.eu-west-3.amazonaws.com
   media_bucket: <the bucket>
   media_region: eu-west-3
   entity: <the organisation's name>
   ```

   Type `media_access_key` and `media_secret_key` once: they are sealed.
3. **Bind it.** An assistant or a workflow that publishes binds its need of the `social/social@1` profile to this
   connector, or calls `publish_media_post` with the outputs of its steps.
4. **Each member who approves a publication** types their **Instagram access token** in
   `{{public_url}}/account#connector-secrets`, next to `social-instagram`. A post leaves with the token of who approved it.

## Test it

1. As a member who typed their token, ask for the authors you may publish as: `list_authors` lists the account.
2. Publish an image, with a workflow whose step wrote a JPEG. Tranibor shows the image and the caption; approve them. The
   post is on the account, and the bucket is empty.
3. Replay the same action: nothing new appears (`created: false`).
4. Ask for the post's figures.
5. Delete the post in the Instagram application.

## When it fails

- **`member_secret_missing`**: the member has not typed their token in My account.
- **`identity_unavailable`**: Instagram refused the token, 60 days old or revoked. Generate a new one and type it again.
- **`refused: forbidden`**: the token lacks a permission. Add it to the application, then generate a new token.
- **`refused: media_rejected`**: Instagram could not use the file. It gives a number, which its documentation explains. When
  every file is refused, Instagram cannot reach the store: open a signed address from outside your network.
- **`refused: not_an_author`**: the publication names another account than the token's.
- **`backend_error`, the media store refused a file**: the access key may not write in the bucket, or the region is not
  the bucket's.
- **`backend_error`, still reading the file**: a long video. Try the action again: it goes on from where it was.
- **`rate_limited`**: the account reached Instagram's ceiling of publications in 24 hours, or the server's
  `daily_post_limit`. Never retry at once.
