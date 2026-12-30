# Microsoft 365 plugin

One MCP server that reads, and from stage 4 writes, Microsoft 365 through Microsoft Graph **as the person a
call is made for**, with their delegated permissions only. It is generic: any assistant binds a need to it; it ships no agent.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `microsoft-365` 0.5.0, core `>=0.34.3,<1.0.0` (the first core that accepts `data_class`, ADR 0351; before it: the manifest's `apiVersion: tranibor/v1`; core 0.26.0 was the first to send a plugin's server the person's `user_consent` token, ADR 0135) |
| Server | [`servers/microsoft-365.yaml`](servers/microsoft-365.yaml), [`server/`](server) | five reads, (stage 4) seven writes and (stage 5) a Teams message over Graph, and its `fake` |
| Procedure | [`procedures/connector.mcp.microsoft-365.md`](procedures/connector.mcp.microsoft-365.md) | the Entra application, its consent, the connector's `user_consent` settings |
| Entra check | [`server/entra/`](server/entra), `python -m tranibor_microsoft_365.entra` | the reference application of each stage (2, 3, 4, 5), and the check that an application asks exactly its stage's permissions |

```sh
tranibor plugin validate plugins/microsoft-365
tranibor plugin pack plugins/microsoft-365 -o microsoft-365-0.1.5.tar.gz   # same bytes every time
```

`validate` reads the whole directory: run it on a clean tree (no `server/.venv` nor caches), as CI does.

## Identity: the person's, never the server's

The connector declares `identity_modes: [user_consent]`: each person connects their own Microsoft 365
account once in the console (`/me/connected-accounts`), the platform seals the refresh token in their
personal space and draws an access token for each call. It sends that token to the server in
`X-Tranibor-User-Token`, next to the platform's own bearer token (`TRANIBOR_SERVER_TOKEN`), which
authenticates Tranibor to the server. A core before 0.30.0 names the header `X-Choregos-User-Token` (the
core's ADR 0226): the server reads the new one first, the former when it is absent (0.1.6).

- The person's token is the only credential the server sends to Graph, and only to
  `https://graph.microsoft.com/v1.0` (a next page elsewhere is refused; no redirect is followed).
- A tool call without it fails with `identity_unavailable` before anything reaches Graph. The server holds
  no secret, no client credential and no storage.
- The connector's configuration is schema-checked so it cannot widen the consent: `user_consent` only, one
  tenant's endpoints (never `common`), and the stage's scopes only.

## The reads

Five operations are reads. Three keep what the person shares with another one. Every result carries `source: microsoft-graph` and `as_of`, and has an output schema.

| Operation | Stage | Graph permission | What it returns |
|:--|:--|:--|:--|
| `list_events_with(start, end \| within_hours, with_upn?, one_to_one_only?, newest_first?, limit?)` | 2 | `Calendars.Read` | the person's events in a window of at most 92 days; with another person (organizer or attendee); `one_to_one_only` keeps exactly two people, rooms aside |
| `search_mail_with(with_upn, since, limit?)` | 3 | `Mail.Read` | per thread: subject, date, sender and snippet of the latest message the other person sent or received |
| `search_chats_with(with_upn, since, limit?)` | 3 | `Chat.Read` | one-to-one and group chats the other person is a member of (not meeting chats): type, topic, member count, latest message's date, sender and snippet |

### The person's own mailbox (`mailbox_reads`)

Off by default. An administrator sets the connector's `mailbox_reads` to `on`; until then both answer `forbidden`
and nothing is sent to Graph. They need stage 3's `Mail.Read` and no other permission. An agent that must stay
minimised (a coach, for instance) binds only the other tools, or uses a connector that leaves the field `off`.

| Operation | Graph | What it returns |
|:--|:--|:--|
| `list_messages(folder?, since?, unread_only?, query?, limit?)` | `GET /me/mailFolders/{inbox\|sentitems\|archive}/messages` | at most 20 messages: id, subject, date, sender, read or not, importance, whether there are attachments, a 300-character snippet. Newest first. `query` is one `$search` phrase; Graph takes no `$filter` beside it, so `since` and `unread_only` are then applied by the server, over a bounded number of pages |
| `read_message(message_id, offset?, max_chars?)` | `GET /me/messages/{id}` (`Prefer: outlook.body-content-type="text"`), `GET .../attachments` | recipients and the whole text as plain text (HTML sent anyway is converted), `max_chars` 500 to 20000 (8000 by default) with `next_offset`; attachments by name, type and size, never their content |

Both are reads of data class `internal`, the server's. The person's own mailbox only: no shared or delegated one.

### Files of OneDrive and SharePoint

This server reads no document. [`documents-sharepoint`](../documents-sharepoint/README.md) searches and reads them,
as the person, with its own connector and consent.

### What an administrator consents to

| To get | Plugin | Delegated permissions |
|:--|:--|:--|
| own calendar | `microsoft-365`, stage 2 | `offline_access`, `Calendars.Read` |
| own mailbox: list, search, read (`mailbox_reads: on`) | `microsoft-365`, stage 3 | stage 2, `Mail.Read` (the stage also carries `Chat.Read`) |
| search and read files | `documents-sharepoint` | `offline_access`, `Files.Read.All`, `Sites.Read.All` |

`Mail.ReadBasic` is narrower than `Mail.Read` but returns neither a body nor a preview nor attachments, so it does
not serve these reads. `Files.Read.All` and `Sites.Read.All` are delegated: they reach what the signed-in person can
already open.

The window is `start` and `end`, not `from` and `to`: `from` is a reserved word of Python, which the MCP
SDK cannot serve as an argument name.

**The three shared reads are minimised on the server**, whatever Graph returns: at most 20 items (and 20 attendees per event); never a
full body, a snippet of at most 300 characters as plain text; never an attachment, nor whether there is
one; a message or chat is returned only when the other person takes part in it, checked on what Graph
returned (Graph's `$search` is fuzzy: a mail that only names the person in its text is dropped); a chat
never lists its members.

**Typed errors**, as `<code>: <why>`: `identity_unavailable` (no person's token, or Graph refused it),
`invalid_arguments` (refused before Graph), `forbidden` (a permission the tenant did not grant, a policy),
`not_found`, `rate_limited`, `upstream_error`. `account_not_connected` is the platform's own answer when
the person has not connected their account: the call never reaches the server.

## The writes (stage 4)

Every write is `access: write` with **`human_approval: true`** (a floor no organisation lowers) and takes the
platform's **`action_key`** as its idempotency key (`platform_arguments`, filled by the platform, never by
an agent). The server stores nothing: the key lives in Microsoft 365.

| Operation | Graph permission | What it does | Idempotency |
|:--|:--|:--|:--|
| `create_draft(action_key, subject, body, to, cc?, mailbox?)` | `Mail.ReadWrite`, `.Shared` | a plain-text draft, no attachment, in the person's mailbox or the shared or delegated one named by `mailbox`; **sends nothing** | the key is a named extended property of the message, searched before anything is created |
| `send_draft(action_key, draft_id, mailbox?)` | `Mail.Send`, `.Shared` | sends one whole draft; the result names the subject and recipients | the send's own key is stamped on the draft first; a replay finds the sent message and sends nothing |
| `draft_reply(action_key, message_id, to, text)` | `Mail.ReadWrite` | a reply to one message of the person's own mailbox, in its thread, as a draft (`createReply`): plain `text` above the quoted original, to its sender alone; **sends nothing** | the key is a named extended property of the reply |
| `send_reply(action_key, message_id, to, text)` | `Mail.ReadWrite`, `Mail.Send` | the same reply, sent and kept in the sent items | a replay finds the sent reply, or sends the draft the first call left, never a second one |
| `create_event(action_key, subject, start, end, attendees?, location?, body?, mailbox?)` | `Calendars.ReadWrite`, `.Shared` | an event of at most 7 days; Graph mails the invitations | the key is Graph's `transactionId` |
| `update_event(action_key, event_id, subject?, start?+end?, attendees?, location?, body?, mailbox?)` | `Calendars.ReadWrite`, `.Shared` | changes the given fields only | a PATCH of the same values leaves the same event |
| `save_attachment_to_site(action_key, message_id, attachment_id, site_id, folder_path, file_name?, mailbox?)` | `Sites.Selected` (and the mail read above) | one file attachment (at most 10 MB) into a folder of a site's default library; never replaces | the file's path and size: same size there is `already_saved`, a different file is `conflict` |

**Nobody sends as someone else without an explicit delegation.** A `mailbox` other than the person's own is
refused with `delegation_required` for `send_draft`, `create_event` and `update_event` (an invitation is a
mail from the calendar's owner) unless the connector's `delegations` names this person for that mailbox,
for example `{"camille.martin@example.test": ["desk@example.test"]}`. It is an extra gate on top of Exchange's own
rights, which still apply (`forbidden` otherwise), and it is empty by default. A draft in a shared or
delegated mailbox does not need it, since a draft sends nothing. A draft written as another mailbox than the one
it is sent from is refused too.

**A reply leaves only for where the message came from.** `to` must be the address of the message's `from`
(case aside), and a `replyTo` that differs from it, a classic fraud, is refused too: `refused`, before anything
is written. Never reply-all, a copy, an added attachment, nor another mailbox than the person's own.

## The Teams message (stage 5)

| Operation | Graph permission | What it does | Idempotency |
|:--|:--|:--|:--|
| `send_chat_message(action_key, to, text)` | `Chat.Create`, `ChatMessage.Send` (and stage 3's `Chat.Read`) | one Teams message from the person to one colleague of the same tenant (`to`, an address), in their one-to-one chat (`POST /chats` returns the existing one); plain `text`, at most 4000 characters, line breaks kept (sent as escaped HTML with `<br>`); answers `chat_id`, `message_id`, `to`, `sent_at` | Teams keeps no key on a message: the same visible text from the person in that chat within 12 hours is `already_sent`, and nothing is sent |

Never to a group, a channel or a meeting chat; never a mention nor an attachment; never as someone else (the
person is bound to the chat by their own directory id). Someone unknown to the tenant's directory, or whose chat
member is of another tenant (a federated or external user Graph resolves), is **`refused`** and nothing is sent.
`human_approval: true` and `action_key`, like every write.

**More typed errors**: `delegation_required`, `conflict` (a different file at the path, a version conflict)
and `invalid_arguments` for a missing or malformed `action_key`. Nothing is written on the fake or on Graph
before the arguments, the delegation and the key are checked.

**Sites.Selected** reaches no site by itself: a SharePoint administrator grants the application each site it may
write to; until then the answer is `forbidden`.

## Stages

| Stage | Delegated permissions | Operations that answer |
|:--|:--|:--|
| 2 | `Calendars.Read`, `offline_access` | `list_events_with` (the others answer `forbidden`) |
| 3 | stage 2, `Mail.Read`, `Chat.Read` | all three, and the two mailbox reads when `mailbox_reads` is `on` |
| 4 | stage 3, `Mail.ReadWrite`, `Mail.ReadWrite.Shared`, `Mail.Send`, `Mail.Send.Shared`, `Calendars.ReadWrite`, `Calendars.ReadWrite.Shared`, `Sites.Selected` | the three reads and the seven writes |
| 5 | stage 4, `Chat.Create`, `ChatMessage.Send` | everything, and `send_chat_message` |

Never an application permission. `python -m tranibor_microsoft_365.entra --stage <2|3|4|5> app.json` checks the
application as Entra holds it (`az ad app show`) against its stage: exactly these permissions, single
tenant, the platform's callback as its only redirect URI, no implicit grant, no public client.

## The fake

`M365_FAKE=1` serves a seeded tenant (`example.test`) from memory, seeded relative to the hour it starts:
Camille's calendar, mail and chats, with Alex (two one-to-one meetings, a meeting of three, a thread, a
one-to-one and a group chat) and Sam (a one-to-one, a mail that names Alex but that Alex never received, a
chat without Alex), and, for the writes, the shared mailbox `desk@example.test`, the delegated one of
`jordan.leroy@example.test` (Exchange rights Camille has), a mail with one invoice attachment, and one
granted SharePoint site; for the Teams message, Camille's existing one-to-one chat with Alex, none yet with Sam,
and `lou.bernard@partner.example`, a person of another tenant the directory still resolves. `fake-stage-3` is
refused every write, `fake-stage-4` every Teams write. The stories in
[`server/evals/stage-4-writes.yaml`](server/evals/stage-4-writes.yaml) and
[`server/evals/stage-5-teams.yaml`](server/evals/stage-5-teams.yaml) are played on it by `tests/test_evals.py`.
Any token reads Camille's data; `fake-expired` is refused (401), `fake-calendar-only`
is a stage-2 tenant (mail and chats answer `forbidden`). The server still refuses a call without a
person's token on the fake.

```sh
cd plugins/microsoft-365/server
uv sync --all-extras --dev
uv run ruff check . && uv run mypy --strict src && uv run pytest -q
M365_FAKE=1 TRANIBOR_SERVER_INSECURE_DEV=1 uv run tranibor-microsoft-365   # local demo, port 8080
```

The package is `tranibor_microsoft_365` and the command `tranibor-microsoft-365` from 0.1.6; the former
`choregos_microsoft_365` (`python -m choregos_microsoft_365.entra` included) and `choregos-microsoft-365`
stay as aliases for the core's ADR 0226 window.
