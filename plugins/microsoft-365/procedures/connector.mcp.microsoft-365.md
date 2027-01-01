---
id: connector.mcp.microsoft-365
title: Connect Microsoft 365, as each person
applies_to: {connector: mcp/microsoft-365}
audience: org_admin
version: 6
reviewed: 2026-12-30
vendor_docs:
  - {title: "Register an application in Microsoft Entra ID", url: "https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app"}
  - {title: "Add and manage application credentials", url: "https://learn.microsoft.com/en-us/entra/identity-platform/how-to-add-credentials"}
  - {title: "Grant tenant-wide admin consent to an application", url: "https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent"}
  - {title: "Microsoft Graph permissions reference", url: "https://learn.microsoft.com/en-us/graph/permissions-reference"}
  - {title: "OAuth 2.0 authorization code flow", url: "https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow"}
  - {title: "az ad app", url: "https://learn.microsoft.com/en-us/cli/azure/ad/app#az-ad-app-show"}
  - {title: "user: revokeSignInSessions", url: "https://learn.microsoft.com/en-us/graph/api/user-revokesigninsessions"}
  - {title: "Controlling app access on specific SharePoint site collections (Sites.Selected)", url: "https://learn.microsoft.com/en-us/graph/permissions-selected-overview"}
  - {title: "Create chat (Chat.Create)", url: "https://learn.microsoft.com/en-us/graph/api/chat-post"}
  - {title: "Send message in a chat (ChatMessage.Send)", url: "https://learn.microsoft.com/en-us/graph/api/chat-post-messages"}
egress: ["graph.microsoft.com", "login.microsoftonline.com"]
values: ["api_url", "public_url", "org"]
fields:
  identity_modes: "[user_consent]: each person connects their own account; the server has no identity of its own"
  user_consent: "the tenant's authorize and token endpoints, the application's client id, the client secret's reference, the scopes of the stage"
  mailbox_reads: "optional, off by default: on lets list_messages and read_message return the person's own mail, bodies included (stage 3, Mail.Read)"
  delegations: "optional, stage 4: for a person, the shared or delegated mailboxes they may send from and write the calendar of; empty means nobody sends as anyone else"
---

## Before you start

- A Microsoft Entra tenant where you can register an application, and someone who can grant tenant-wide
  admin consent (a Privileged Role Administrator, Cloud Application Administrator or Application
  Administrator).
- The `microsoft-365` plugin installed in your organisation (Catalogue, **Plugins**). Its server runs in
  the platform; there is nothing to host. A plugin that brings a server needs a second person's approval.
- A platform administrator of this Tranibor deployment: the application's client secret is read from the
  deployment's environment (`env:`), which only they write.
- Decide the stage. **Stage 2** reads the calendar only (`list_events_with`). **Stage 3** adds the mail
  and Teams chats a person shares with another (`search_mail_with`, `search_chats_with`). **Stage 4** adds
  the writes (`create_draft`, `send_draft`, `draft_reply`, `send_reply`, `create_event`, `update_event`,
  `save_attachment_to_site`), each
  of which waits for a person's approval in Tranibor. **Stage 5** adds `send_chat_message`, a Teams message
  from the person to one colleague of your organisation, under the same approval. Start with stage 2; moving up a stage is a new
  consent, by the tenant and then by each person.
- This procedure is written from Microsoft's documentation and the plugin's fake tenant; it has not yet
  been run end to end against a live tenant.

## At Microsoft Entra

1. **Register the application.** Entra admin center, Identity, Applications, App registrations, **New
   registration**: name `tranibor-microsoft-365` (an application registered from an earlier version of this
   page as `choregos-microsoft-365` keeps its name: the name is only a label, nothing reads it), supported
   account types **Accounts in this
   organizational directory only** (single tenant). Redirect URI: platform **Web**,
   `{{api_url}}/api/v1/me/connected-accounts/callback`. Register.
2. **Copy two ids** from its Overview: the Application (client) ID and the Directory (tenant) ID.
3. **Keep `User.Read` from stage 4 on.** Entra adds it by default. Up to stage 3 remove it; from stage 4 keep
   it: the writes read `GET /me` (the person's own address and id, nothing else of the profile), which Graph
   grants with `User.Read`. The platform asks Graph for the scopes below only.
4. **Add the stage's delegated permissions.** API permissions, **Add a permission**, Microsoft Graph,
   **Delegated permissions**: `offline_access` and `Calendars.Read` (stage 2); add `Mail.Read` and
   `Chat.Read` for stage 3; add for stage 4 `Mail.ReadWrite`, `Mail.ReadWrite.Shared`, `Mail.Send`,
   `Mail.Send.Shared`, `Calendars.ReadWrite`, `Calendars.ReadWrite.Shared`, `Sites.Selected` and `User.Read`; add for
   stage 5 `Chat.Create` and `ChatMessage.Send`. Never an application permission, never a `.All`, never
   `Chat.ReadWrite`: the server acts only as a person.
5. **Grant admin consent** for the tenant (**Grant admin consent for <tenant>**), so that each person is
   not asked to consent on their own. Every permission shows *Granted*.
6. **A client secret.** Certificates & secrets, **New client secret**, an expiry your policy allows (note
   the date: Tranibor cannot read Graph for anyone once it expires). Copy its **Value** once and hand it to
   the platform administrator through your secret manager, never by mail or chat.
7. **Authentication.** Leave implicit grant off (no access tokens, no ID tokens) and **Allow public client
   flows** off.
8. **Check it automatically.** With the Azure CLI, export the application as Entra holds it and run the
   plugin's check for your stage, from the plugin's `server/` directory:
   `az ad app show --id <client id> > app.json`, then
   `uv run python -m tranibor_microsoft_365.entra --stage 2 app.json` (`--stage 3`, `--stage 4`, `--stage 5`). It prints `ok`, or each permission,
   redirect URI or setting that breaks the stage's rules. The plugin's `server/entra/stage-2.json`,
   `stage-3.json`, `stage-4.json` and `stage-5.json` are the reference applications.

## Permissions

- Delegated only: Tranibor reads Microsoft 365 as the person who asks, never with an identity of its own,
  so Microsoft 365 decides what that person may read. A call without the person's connected account is
  refused before anything reaches Graph.
- Stage 2: `Calendars.Read` (their calendar) and `offline_access` (a refresh token, sealed in the person's
  own space in Tranibor). Stage 3 adds `Mail.Read` (their mailbox) and `Chat.Read` (their Teams chats).
- Stages 2 and 3 write nothing to Microsoft 365. The server stores nothing; it returns at most 20 items,
  300-character snippets, never a full body nor an attachment, and only mail and chats the other person
  takes part in.
- `mailbox_reads: on` (off by default) adds `list_messages` and `read_message`: each person's own inbox, sent and
  archive, and one message's text (at most 20000 characters a call), attachments named and never downloaded. It
  needs `Mail.Read` (stage 3) and no new consent. Decide it knowingly: every assistant bound to these two tools can
  then read the mail of the person who asks, and what it reads goes to the model. Documents of OneDrive and
  SharePoint are another plugin (`documents-sharepoint`: `Files.Read.All`, `Sites.Read.All`).
- Stage 4 adds `Mail.ReadWrite` (drafts in their mailbox), `Mail.Send` (sending a draft), `Calendars.ReadWrite`
  (events), their `.Shared` twins for a shared or delegated mailbox or calendar, and `Sites.Selected`
  (SharePoint). Every write is declared `human_approval: true`: a person approves it in Tranibor before it
  reaches the server, and an organisation can raise that floor, never lower it. Microsoft 365's own rights
  (full access, send as) still decide which other mailboxes a person reaches.
- **Sites.Selected reaches nothing by itself.** A SharePoint administrator grants the application each site it
  may write to (Graph `POST /sites/{site-id}/permissions`, role `write`); until then `save_attachment_to_site`
  answers `forbidden`. Attachments are saved only on such a site, never over an existing file.
- **Nobody sends as someone else without an explicit delegation.** `send_draft` and the calendar writes on
  another person's mailbox are refused with `delegation_required`, before anything can be sent, unless the
  connector's `delegations` names this person for that mailbox. Drafts in a shared or delegated mailbox do
  not need it (a draft sends nothing).
- `draft_reply` and `send_reply` (stage 4, `Mail.ReadWrite` and `Mail.Send`) answer one message of the person's
  own mailbox, to its sender alone: another address, or a `replyTo` that differs from the sender, is `refused`
  and nothing is written. Never reply-all, a copy nor an added attachment.
- Stage 5 adds `Chat.Create` (find the person's existing one-to-one chat with a colleague, or create it) and
  `ChatMessage.Send` (send a message in it), the least privileged delegated permissions of Graph's
  [Create chat](https://learn.microsoft.com/en-us/graph/api/chat-post) and
  [Send message in a chat](https://learn.microsoft.com/en-us/graph/api/chat-post-messages). Neither requires
  admin consent on its own; grant it for the tenant anyway (step 5), so nobody is asked. `send_chat_message`
  also reads the chat's members and its latest messages with stage 3's `Chat.Read`. A message goes one-to-one
  from the person to one colleague of the tenant, plain text, never with a mention nor an attachment, never
  to a group, a channel or a meeting; anyone outside the tenant, or unknown to its directory, is `refused` and
  nothing is sent. Teams keeps no idempotency key on a message: a replay is recognised by the same text from
  the person in that chat within 12 hours, so the same reminder twice within 12 hours leaves once.
- The client secret stays with the platform, which redeems each person's code and refreshes their token;
  the server never receives it.

## In Tranibor

1. **The client secret (platform administrator).** Put the secret's value in the API's environment as
   `CONNECTOR_MICROSOFT_365_CLIENT_SECRET` (from your secret manager, as for any `env:` reference of the
   deployment), and allow `login.microsoftonline.com` and `graph.microsoft.com` in the organisation's
   network bounds.
2. **Declare the consent on the connector.** The plugin's install created the connector `microsoft-365`.
   Set its configuration (Connectors, `microsoft-365`, or `PATCH {{api_url}}/api/v1/orgs/{{org}}/connectors/microsoft-365`
   with a `config` body) to:

   ```yaml
   identity_modes: [user_consent]
   user_consent:
     authorization_endpoint: https://login.microsoftonline.com/<tenant id>/oauth2/v2.0/authorize
     token_endpoint: https://login.microsoftonline.com/<tenant id>/oauth2/v2.0/token
     client_id: <client id>
     client_secret_ref: env:CONNECTOR_MICROSOFT_365_CLIENT_SECRET
     scopes: [offline_access, Calendars.Read]          # stage 3: add Mail.Read and Chat.Read; stages 4 and 5: see Permissions
   # mailbox_reads: "on"   # stage 3: the person's own mail, bodies included (off by default)
   # stage 4 only, and only to let someone act as a shared or delegated mailbox (none by default):
   # delegations: {"camille.martin@example.test": ["desk@example.test"]}
   ```

   The server's schema refuses another mode, a multi-tenant endpoint (`common`, `organizations`) and any
   other scope. Microsoft offers no revocation endpoint for these tokens: leave none.
3. **Bind it.** An assistant that needs Microsoft 365 binds its need to this connector with the
   `user_consent` identity (the installation's bindings). Its tools are `<need>__list_events_with`, at
   stage 3 `<need>__search_mail_with` and `<need>__search_chats_with`, and at stage 4 `<need>__create_draft`,
   `<need>__send_draft`, `<need>__draft_reply`, `<need>__send_reply`, `<need>__create_event`, `<need>__update_event` and `<need>__save_attachment_to_site`, and at
   stage 5 `<need>__send_chat_message`.
4. **Each person connects their account** once, at `{{public_url}}/me/connected-accounts`: **Connect**
   next to `microsoft-365`, then Microsoft's sign-in. Until they do, a tool answers
   `account_not_connected` with that page's address, and the assistant goes on without the source.

## Test it

1. As a person who connected their account, ask an assistant bound to the connector for your meetings of
   the next 24 hours: it calls `list_events_with` with `within_hours: 24` and lists them, each with its
   `as_of`.
2. Ask for your one-to-one meetings with a colleague: `one_to_one_only` leaves out a meeting of three.
3. Stage 3: ask for your recent mail with that colleague. Only threads they sent or received come back,
   each with a snippet, never a body nor an attachment.
4. Stage 4: ask for a draft of a short mail to a colleague: it appears in your Drafts, and nothing is sent.
   Ask to send it: Tranibor shows the approval; once you approve, the mail leaves, and asking again does not
   send a second one. Ask for the same from a shared mailbox you reach: the draft is made, the send is
   refused with `delegation_required` until `delegations` names you for it.
5. Stage 5: ask for a short Teams message to a colleague. Tranibor shows the approval; once you approve, it
   arrives in your one-to-one chat with them, from you, and asking again does not send it twice. Ask for the
   same to an address outside your organisation: `refused`, nothing is sent.
6. Disconnect your account at `{{public_url}}/me/connected-accounts`: the next call answers
   `account_not_connected` and nothing reaches Microsoft.

## When it fails

- **`account_not_connected`**: the person has not connected their account, or disconnected it, or the
  connector's consent settings changed since they connected (Tranibor then asks them to connect again).
- **`identity_unavailable`**: no person's token came with the call (the need is not bound `user_consent`),
  or Microsoft refused it: expired, revoked, or the client secret expired. Renew the secret, then each
  person connects again.
- **`forbidden`**: the tenant has not consented to the permission the tool needs (`search_mail_with` at
  stage 2, for instance), or a Conditional Access policy refuses the platform. Grant the stage's consent
  again; check the sign-in logs of the application.
- **AADSTS50011** at sign-in: the redirect URI is not exactly
  `{{api_url}}/api/v1/me/connected-accounts/callback`.
- **AADSTS65001** at sign-in: admin consent was not granted, or a scope asked is not on the application.
- **`delegation_required`**: the write is on another person's mailbox or calendar and the connector's
  `delegations` does not name this person for it. Add it only with that person's explicit agreement.
- **`conflict`**: a different file already sits at the target path of `save_attachment_to_site`; nothing was
  replaced. Choose another `file_name` or folder.
- **`refused`** (a reply): `to` is not the address the message comes from, or the message asks for replies
  elsewhere (`replyTo`); nothing was written.
- **`refused`**: a Teams message to someone who is not a colleague of your tenant (unknown to its directory,
  or a guest or federated user of another organisation); nothing was sent.
- **`rate_limited`**: Microsoft throttled the calls; the message says when to retry.
- **To cut every access of a person at once**, beyond disconnecting their account: revoke their sessions in
  Entra (`revokeSignInSessions`), which invalidates the refresh token Tranibor holds.
