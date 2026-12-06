# Microsoft 365 desk plugin

An IT desk's requests as Tranibor work items, from two Microsoft 365 intake channels, and the requester
answered in the original thread:

1. **A shared mailbox** (`it-desk@contoso.com`), read and answered with Microsoft Graph application
   permissions that Exchange **RBAC for Applications** restricts to that one mailbox. Polled; no Graph
   subscription.
2. **Teams channels through a bot**: a message that mentions the bot reaches the platform's webhook as a
   Bot Connector activity; the server verifies its JWT, reads the message with Graph (the Teams app's
   resource-specific consent `ChannelMessage.Read.Group`) and replies in the thread through the Bot
   Connector.

From 0.2.0 the same server also runs **a finance mailbox** (sales administration, accounts payable): it
puts a message in a configured Outlook category, forwards it to an allowed address only (an accounting
system's collection address) under a person's approval, and files its attachments into one SharePoint
document library (`Sites.Selected`). **The fraud rule**: a message asking to change bank details is flagged
(`fields.fraud_signals: ["bank_details_change"]`) and never processed — `reply`, `forward` and
`file_attachment` refuse it — and IBAN-shaped text is masked in everything the server returns.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `microsoft-365-desk` 0.2.0, core `>=0.30.0,<1.0.0` (the manifest's `apiVersion: tranibor/v1`; core 0.28.0 was the first with `webhook.forward_authorization`, ADR 0198) |
| Server | [`servers/desk.yaml`](servers/desk.yaml), [`server/`](server) | the MCP server `desk`: a plugin tracker (`implements: [tracker]`), its `reply`, a finance mailbox's four tools, and its `fake` (scenes `default`, `finance`) |
| Tracker profile | [`server/TRACKER_PROFILE.md`](server/TRACKER_PROFILE.md) | keys, every tool's mapping, idempotence |
| Procedure | [`procedures/connector.mcp.microsoft-365-desk.md`](procedures/connector.mcp.microsoft-365-desk.md) | the Entra application, the mailbox's RBAC scope, the Azure Bot, the Teams app |
| Teams app | [`teams/manifest.json`](teams/manifest.json), [`teams/build_app.py`](teams/build_app.py) | a Teams app manifest (v1.16) template — the bot and the RSC permission — and the script that fills it and zips it with its two icons (`server/tests/test_teams_app.py`). Not part of the packed plugin (only what `contents` declares is) |
| End to end | [`e2e/test_m365_desk_on_the_core_bench.py`](e2e/test_m365_desk_on_the_core_bench.py) | the `access-requests-m365` template on this server, on the core's e2e bench: a mail granted by the CRM's approvers and answered in its thread, a Teams mention answered by a person of the desk (CI's `e2e` job) |

```sh
tranibor plugin validate plugins/microsoft-365-desk
tranibor plugin pack plugins/microsoft-365-desk -o microsoft-365-desk-0.2.0.tar.gz   # same bytes every time
```

`validate` reads the whole directory: run it on a clean tree (no `server/.venv` nor caches), as CI does.

## Setting it up

In short (the procedure has every click and command):

1. **An Entra application** (single tenant, no redirect URI, `User.Read` removed) and a client secret.
2. **RBAC for Applications on the one mailbox**: in Exchange Online, the application's service principal,
   a management scope holding the shared mailbox only, and the roles `Application Mail.ReadWrite` and
   `Application Mail.Send` on that scope; no Graph mail permission granted in Entra.
3. **An Azure Bot** (for Teams) on that application, its messaging endpoint the plugin server's webhook
   URL, with the Microsoft Teams channel.
4. **The Teams app** (for Teams): `python teams/build_app.py --client-id <client id> --developer "<your
   organisation>" --website https://<your site> -o it-desk.zip` builds the package (the bot and the
   resource-specific permission `ChannelMessage.Read.Group`); upload it, and the team's owner adds it and
   consents. A built package is never committed (`.gitignore`).
5. **Configure the plugin's server** (Catalogue, **Plugins**, `microsoft-365-desk`, **Configure**) with the
   fields below.
6. **Make a project from the template `access-requests-m365`**, whose tracker is this server
   (`plugin:microsoft-365-desk/desk`) and whose start label is `start_label`.

The server's configuration fields ([`servers/desk.yaml`](servers/desk.yaml), `config_schema`). At least
one channel, `mailbox` or `teams`, is configured: the server refuses to start otherwise.

| Field | Required | What it is | Secret |
|:--|:--|:--|:--|
| `tenant_id` | yes | the Directory (tenant) ID of the Microsoft Entra tenant | no |
| `client_id` | yes | the Application (client) ID of the Entra application (the bot's Microsoft App ID too) | no |
| `client_secret` | yes | a client secret of the Entra application | yes: sealed, never shown again |
| `mailbox` | no | the shared mailbox's address, e.g. `it-desk@contoso.com` (the only mailbox RBAC lets the application reach) | no |
| `teams` | no | the Teams channels whose bot mentions become work items, each `{team_id, channel_id}` (at most 20) | no |
| `bot_app_id` | no | the bot's Microsoft App ID, when it is not `client_id` (its secret is still `client_secret`) | no |
| `bot_tenant_id` | no | where the bot gets its token: empty for a single-tenant bot (Azure Bot's default type), from `tenant_id`; `botframework.com` for a multi-tenant bot | no |
| `service_url` | no (default `https://smba.trafficmanager.net/teams/`) | the Bot Connector URL replies go to until a verified activity of the channel names its own | no |
| `start_label` | no (default `agent-ready`) | the label a request carries until Tranibor takes it (the project's start label) | no |
| `categories` | no | a finance mailbox: the Outlook categories `set_category` may put on a message (at most 20); none, the tool is refused | no |
| `forward_to` | no | a finance mailbox: the only addresses `forward` may send to (at most 10); none, the tool is refused | no |
| `filing_drive_id` | no | a finance mailbox: the drive id (`b!…`) of the document library `file_attachment` files into (`Sites.Selected` on its site); none, the tool is refused | no |
| `filing_root` | no (default `Mailbox attachments`) | the folder of that library under which every attachment is filed | no |

The full procedure, [`procedures/connector.mcp.microsoft-365-desk.md`](procedures/connector.mcp.microsoft-365-desk.md)
(`applies_to: {connector: mcp/microsoft-365-desk}`), is shown in the console when the server is configured,
and is published on the core's documentation site, from core 0.28.2 (ADR 0215). An older core shows the
generic MCP procedure there; the procedure itself is still installed with the plugin.

## The tools

| Tool | Access | What it does |
|:--|:--|:--|
| `tracker_fetch_item` | read | a request by key: subject, plain-text body (≤ 8000 characters), requester, link, state. Mail: `mail:<immutable id>`; Teams: `teams:<conversationId>;<activityId>` |
| `tracker_list_candidates` | read | the Inbox's messages no one took (no `Tranibor:` category, nor the former `Choregos:`), newest first, without automatic messages (auto-replies, out-of-office, delivery reports) nor follow-ups of a thread already taken. Teams: none, events only |
| `tracker_parse_event` | read | a Bot Connector delivery: its JWT verified, a message that mentions the bot in a configured channel becomes `tracker.item.created`; any other message of the channel gives nothing |
| `tracker_create_item` | write | refused: requests come from the mailbox and the channels |
| `tracker_set_state` | write | mail: the category `Tranibor: <state>` (the status, else the state the label names); Teams: nothing |
| `tracker_upsert_status` | write | mail: Tranibor's status in an extended property of the message, never seen by the requester; Teams: nothing |
| `tracker_close` | write | mail: `Tranibor: Done`; nothing sent; Teams: nothing |
| `tracker_comment` | write, `platform_arguments: [action_key]` | nothing: a successful no-op (below) |
| `reply` | write, `platform_arguments: [action_key, work_item_key]` | the agent's answer to the requester (a mail to the sender only, or a Teams reply in the thread), plain text ≤ 4000 characters, only in the thread of the action's own work item or of its fan-out parent; refused without a work item, with an IBAN in its text, or for a message flagged `bank_details_change`. No `human_approval` floor: a write waits for approval by default, and the organisation's policy decides |
| `list_attachments` | read | a mail message's attachments: id, name, kind (`file`, `item`, `reference`), content type, size, inline or not; never their content |
| `set_category` | write | puts a mail message in one configured category; another configured category is replaced, Tranibor's state and a person's own categories are kept; idempotent |
| `forward` | write, **`human_approval: true`**, `platform_arguments: [action_key, work_item_key]` | forwards a mail message with its attachments to one of `forward_to` only, a plain-text comment ≤ 4000 characters above it, once per governed action, for the action's own work item; refused with an IBAN in the comment or for a flagged message |
| `file_attachment` | write | files one file attachment (≤ 25 MB) into the document library, under `filing_root` and an optional `folder` (at most six segments, never `..`); never overwrites: the same file already there is the filing made (`filed: false`), another of that name is refused; refused for a flagged message |

A key that is not this desk's (a fan-out child's `mail:<id>.<n>`, another tracker's) is refused by a read
and by `reply`, and is a successful no-op for every write the platform mirrors, so a child's state never
fails on the parent's tracker. A child's action may still `reply`: its `work_item_key` (`<key>.<n>`) names
its parent's thread.

**Only messages the platform took are categorised.** The core mirrors every state with a label
(`tranibor:<state>` when the workflow maps none; `choregos:<state>` from a core before 0.30.0) and a status
when it maps one; `tracker_set_state` writes the category from either, so a taken message leaves the
candidates, and an untaken one stays.

**`tracker_comment` writes nothing.** The core's adapter calls it for the platform's own comments on
the tracker (a human request's question with a console link, the answer to a `/tranibor` command…).
Those are for the platform's people, not the requester: on this tracker they are a successful no-op.
Only `reply`, a governed action's effect whose text a workflow decides, writes in the requester's
thread.

## Idempotence

- **A mail reply** carries the action key in a single-value extended property. Before sending, Sent Items
  is searched for it (found: nothing is sent), then Drafts (a draft an interrupted attempt left is sent,
  not duplicated). Residual window: a replay between `send` and the moment Sent Items shows the message.
- **A Teams reply** carries a visible reference, `Ref: desk-<12 hex>`, derived from the action key, which is
  also the outgoing activity's `id`. It is not sent again when this process already sent it, when Graph
  shows a reply of the bot carrying the reference in the thread, or when the Bot Connector answers `409`
  (Teams is not known to keep client ids: a last resort). Residual window: a new process (a restart, a
  second replica) replaying the action before Graph shows the first reply sends it twice — a test says so
  (`test_reply.py::test_the_residual_window_a_restart_while_graph_lags`).
- **State writes** are idempotent PATCHes (`changed`/`written`/`closed: false` when nothing changes); with
  nothing to write they call nobody, and on a message that is gone they are a successful no-op.
- **A mail reply's draft is born marked**: one `createReply` carries the recipient (the sender, never the
  Reply-To, no Cc nor Bcc), the body and the action's property. Graph documents that call's `message` for
  its body only: a tenant that refuses the rest (`400`) gets the documented sequence — a bare
  `createReply`, an update of the draft, `send` — whose cut between the first two leaves an unmarked
  draft that is never sent.

- **A forward** is marked like a mail reply (the property holds `forward:<action key>`): Sent Items, then
  Drafts, are searched before anything is created; `createForward` carries the recipient, the comment and
  the mark in one call, with the documented two-step fallback on a `400`.
- **A filing** is a simple upload with `conflictBehavior=fail`: a `409` reads the file there, and the same
  size is the filing already made.

## Choices

- **Keys.** The profile bounds a key to 128 characters. Mail keys use Graph **immutable** ids (every call
  sends `Prefer: IdType="ImmutableId"`; ~70 characters, unchanged when a message moves); an id longer than
  119 characters is never made into a key, so that a fan-out child's `mail:<id>.<n>` (n up to 99) fits too,
  and `tracker_list_candidates` says how many it skipped. A Teams key holds the channel, the thread's root
  and the message (~90 characters, at most 125): enough to read it and to reply in its thread, with no
  state of the server's own.
- **Teams deliveries.** `channelData.team.id` is the team's thread id (`19:…@thread.tacv2`), not its group
  id: the configured channel (also the conversation's) and the tenant decide, and `team.aadGroupId`, when
  sent, must be the configured `team_id`. Every channel message is delivered (resource-specific consent):
  only one that mentions the bot is a request. The Bot Framework's keys are read one at a time, at most
  every 5 minutes for an unknown key id, 30 seconds after a failed read.
- **The Bot Connector's service URL** is not in the key (it would not fit). The server keeps the service
  URL of each channel's last verified activity in memory, and uses `service_url` (default
  `https://smba.trafficmanager.net/teams/`) when it has none (after a restart). A service URL outside
  `smba.trafficmanager.net`, the declared egress, is never used: the bot's token goes nowhere else.
- **Text.** HTML is reduced to plain text (no tag, style, script, image: nothing remote is fetched). A
  mail reply is sent as `text`; a Teams reply as `xml` with every character of the input escaped, so
  nothing of it is markup.
- **`POST /events`** answers the same as `tracker_parse_event`, its body `{headers, body}`, behind the
  platform's token: the platform itself calls the tool over `/mcp`, with the delivery's `Authorization`
  forwarded (core ADR 0198).

## What it does not do

- **Attachments' content**: never read nor returned to the agent (an item says `has_attachments`;
  `list_attachments` gives names and sizes); `file_attachment` copies a file into the library without
  reading it, and `forward` sends it on with the message.
- **Bank details**: an IBAN never reaches the agent (masked) nor leaves through the server (refused in a
  reply or a forward's comment); a request to change bank details is flagged, never processed. The rule
  matches words (French, English, Dutch, German): a phrasing it misses reaches a person like any message.
- **Payments**: none, ever.
- **Teams one-to-one and group chats**: only the configured channels (`team` scope); a chat with the bot
  gives no work item.
- **Graph change notifications** (subscriptions): the mailbox is polled.
- **Prompt-injection detection**: every subject, body and message is third-party data the agent must read
  as data; the server does not judge it.
- **State on Teams**: Teams keeps none of Tranibor's; state writes on a Teams item do nothing.
- **Sovereign clouds**: Graph, Entra and the Bot Connector of the commercial cloud only (fixed hosts).

## The server

`server/` is a Python 3.12 package (`tranibor_m365_desk`): MCP over streamable HTTP (stateless, JSON
responses) at `/mcp` behind the platform's bearer token (`TRANIBOR_SERVER_TOKEN`), `/healthz` open.
`M365_DESK_FAKE=1` runs it on a seeded in-memory tenant (`fake.py`): Entra, Graph (the shared mailbox
with three messages — plain, HTML, already taken — and a Teams thread), the Bot Framework's keys (a test
issuer with its own RSA key), the Bot Connector, which records replies, and one document library.
`M365_DESK_FAKE_SCENE=finance` adds a supplier's invoice with its PDF and a request to change bank details
(the fraud attempt). The platform runs the fake with that variable and its token only (`fake` in
`servers/desk.yaml`).

```sh
cd plugins/microsoft-365-desk/server
uv sync --all-extras --dev
uv run ruff check . && uv run ruff format --check . && uv run mypy --strict src && uv run pytest -q
```

**The former name, `choregos`** (the core's ADR 0226). From 0.1.3 (plugin 0.1.3) the server writes
`Tranibor: <state>` categories and the extended properties `tranibor-status-<marker>` and `tranibor-action`.
What a server before it left in the mailbox is still read: a message categorised `Choregos: …` stays taken,
with its thread's follow-ups, and its state is read; a state change replaces the former category by the new
one, so a message never carries two states, and a message closed as `Choregos: Done` is left as it is; a
status kept in `choregos-status-<marker>` is not written again; a reply marked `choregos-action` is the reply
already made. An Outlook view, a search folder or a mailbox rule of the desk that keys on `Choregos:` moves to
`Tranibor:` (or matches both). The package is `tranibor_m365_desk` and the command `tranibor-m365-desk`;
`choregos_m365_desk` and `choregos-m365-desk` stay as aliases for the core's window.

The tests check every tracker answer against the core's normative profile
(`packages/contracts/schemas/plugin-tracker-profile.schema.json`) when a core checkout is found
(`TRANIBOR_CORE`, else `../tranibor` beside this repository); without it they still run, and
`test_the_core_profile_is_there` is skipped with the reason.
