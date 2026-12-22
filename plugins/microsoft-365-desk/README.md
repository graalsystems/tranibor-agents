# Microsoft 365 desk plugin

A desk's requests (an IT desk's, or a finance mailbox's) as Tranibor work items, from two Microsoft 365
intake channels, and the requester answered in the original thread:

1. **A shared mailbox** (`it-desk@contoso.com`), read and answered with Microsoft Graph application
   permissions that Exchange **RBAC for Applications** restricts to that one mailbox. Polled; no Graph
   subscription.
2. **Teams channels through a bot**: a message that mentions the bot reaches the platform's webhook as a
   Bot Connector activity; the server verifies its JWT, reads the message with Graph (the Teams app's
   resource-specific consent `ChannelMessage.Read.Group`) and replies in the thread through the Bot
   Connector.

**A finance mailbox** (0.2.0), one instance per mailbox (Boreal Conseil's `adv@boreal-conseil.example`): the
shared mailbox polled and each mail a request, as above, plus [configurable categories](#a-finance-mailbox),
the sorting of a mail's attachments, a `forward` to a named collection mailbox under a person's approval, and
a **fraud rule**: a mail that asks to change bank details (IBAN, RIB) is signalled and never replied to,
forwarded nor filed by the platform.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `microsoft-365-desk` 0.2.2, core `>=0.34.3,<1.0.0` (the first core that accepts `data_class`, ADR 0351; before it: the manifest's `apiVersion: tranibor/v1`; core 0.28.0 was the first with `webhook.forward_authorization`, ADR 0198) |
| Server | [`servers/desk.yaml`](servers/desk.yaml), [`server/`](server) | the MCP server `desk`: a plugin tracker (`implements: [tracker]`), its `reply`, a finance mailbox's `classify_attachments`, `forward` and `flag_fraud_risk`, and its `fake` |
| Tracker profile | [`server/TRACKER_PROFILE.md`](server/TRACKER_PROFILE.md) | keys, every tool's mapping, idempotence |
| Entra application | [`server/entra/desk.json`](server/entra/desk.json), [`server/src/tranibor_m365_desk/entra.py`](server/src/tranibor_m365_desk/entra.py) | the application as it must be (single tenant, **no** permission: the mail rights are Exchange roles), its automated check, and the Exchange PowerShell for the two roles on one scope per mailbox |
| Evals | [`server/evals/finance-mailbox.yaml`](server/evals/finance-mailbox.yaml) | stories of a finance mailbox on the fake, played by `server/tests/test_evals.py`, which shows the fraud stories turn red without the rule |
| Procedure | [`procedures/connector.mcp.microsoft-365-desk.md`](procedures/connector.mcp.microsoft-365-desk.md) | the Entra application, the mailbox's RBAC scope, the Azure Bot, the Teams app |
| Teams app | [`teams/manifest.json`](teams/manifest.json), [`teams/build_app.py`](teams/build_app.py) | a Teams app manifest (v1.16) template — the bot and the RSC permission — and the script that fills it and zips it with its two icons (`server/tests/test_teams_app.py`). Not part of the packed plugin (only what `contents` declares is) |
| End to end | [`e2e/test_m365_desk_on_the_core_bench.py`](e2e/test_m365_desk_on_the_core_bench.py) | the `access-requests-m365` template on this server, on the core's e2e bench: a mail granted by the CRM's approvers and answered in its thread, a Teams mention answered by a person of the desk (CI's `e2e` job) |

```sh
tranibor plugin validate plugins/microsoft-365-desk
tranibor plugin pack plugins/microsoft-365-desk -o microsoft-365-desk-0.1.2.tar.gz   # same bytes every time
```

`validate` reads the whole directory: run it on a clean tree (no `server/.venv` nor caches), as CI does.

## Setting it up

In short (the procedure has every click and command):

1. **An Entra application** (single tenant, no redirect URI, **no API permission**, `User.Read` removed;
   one application per mailbox) and a client secret. `server/entra/desk.json` is the application as it must
   be, and `python -m tranibor_m365_desk.entra check app.json` checks it.
2. **RBAC for Applications on the one mailbox**: in Exchange Online, the application's service principal,
   a management scope holding the shared mailbox only, and the roles `Application Mail.ReadWrite` and
   `Application Mail.Send` on that scope; no Graph mail permission granted in Entra. These two roles are all
   a finance mailbox needs too (`python -m tranibor_m365_desk.entra rbac` prints the commands).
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
| `categories` | no | a finance mailbox's kinds of request, each `{name, keywords, description?}` (at most 30), most specific first | no |
| `forward_targets` | no | the mailboxes `forward` may send to, each `{name, address}` (at most 10); none: `forward` refuses everything | no |
| `start_label` | no (default `agent-ready`) | the label a request carries until Tranibor takes it (the project's start label) | no |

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
| `reply` | write, `platform_arguments: [action_key, work_item_key]` | the agent's answer to the requester (a mail to the sender only, or a Teams reply in the thread), plain text ≤ 4000 characters, only in the thread of the action's own work item or of its fan-out parent; refused without a work item. No `human_approval` floor: a write waits for approval by default, and the organisation's policy decides |

| `classify_attachments` | read | what each attachment of a mail is (`pdf`, `image`, `spreadsheet`, `document`, `archive`, `mail`, `data`, `link`, `other`; `unsafe` for a program, a script, a page, a macro workbook or a link), its suggested category and the folder it would be filed in (`<category or unsorted>/<year>/<month>`). Names, types and sizes: never an attachment's content |
| `forward` | write, **`human_approval: true`**, `platform_arguments: [action_key, work_item_key]` | the mail, with its attachments, to a configured `forward_targets` entry **by name** (never an address), plain-text comment ≤ 1000 characters, once per `action_key`, for the action's own work item only |
| `flag_fraud_risk` | write, **`human_approval: true`**, `platform_arguments: [action_key]` | the category `Tranibor: Fraud risk` on the mail, where a person sees it; idempotent |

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

## A finance mailbox

Two optional fields of the configuration make an instance a finance mailbox; a desk configured without them is
the IT desk of before.

- **`categories`**: the kinds of request, each `{name, keywords, description?}` (`supplier-invoice`,
  `credit-note`, `claim`…). They are tried **in the order configured**, the specific ones first (a claim about an
  invoice mentions the invoice): the first whose keyword is in the subject or an attachment's name wins, else
  the first found in the first 3000 characters of the body. The result is a **suggestion**: `fields.category` of
  the work item (`null` when none matches) and `category` of each attachment. Nothing acts on a category without
  a workflow's or a person's say. Keywords are matched without case or accents, from the start of a word.
- **`forward_targets`**: the mailboxes `forward` may send to, each `{name, address}`, never the desk's own. The
  agent passes a **name**; an address it types is refused, so a mail that tells the agent to forward it
  somewhere cannot name a destination. None configured: `forward` refuses everything.
- **Attachments** are sorted by name, type and size, with the same keywords: the server never downloads an
  attachment. Filing them (SharePoint) is the `microsoft-365` plugin's `save_attachment_to_site`, whose
  `folder_path` the `folder` of `classify_attachments` suggests.

### The fraud rule

A mail that asks to change bank details is the classic payment fraud, and the organisation's red line is that
it is **signalled, never processed**. The server decides it, on the message itself, not the agent
([`fraud.py`](server/src/tranibor_m365_desk/fraud.py)):

- A mail is flagged when a **bank term** (IBAN, RIB, BIC/SWIFT, "bank details", "coordonnées bancaires",
  "rekeningnummer"… or a string shaped like an IBAN) is within 160 characters of a **change** ("changed",
  "updated", "replaced", "no longer", "désormais", "gewijzigd"…), or follows an adjective of newness ("new IBAN",
  "nouveau RIB"). It reads the subject, the body and the **names** of the attachments (`new-bank-details.pdf`),
  folded first (case, accents, zero-width characters, `R.I.B.`). English, French and Dutch.
- A supplier's invoice that only **prints** its IBAN is not flagged.
- A flagged mail's work item carries the label `fraud-risk` and **not** the start label: the platform starts no run
  on it. `reply`, `forward` and `classify_attachments` answer **`fraud_risk`** without sending, drafting or
  reading anything more, whatever the agent argues and whatever a person approved: there is no argument that lifts it.
- `flag_fraud_risk` (approved by a person) writes `Tranibor: Fraud risk` on a mail the rule did not catch; the
  mail is then refused the same way, and the state survives the platform's own state writes.
- The reasons it gives are the rule's own sentences, never a quotation of the mail.

What it does **not** do: it does not read an attachment's content (a RIB sent as a PDF with a neutral name and
a neutral text is not caught); it reads English, French and Dutch only; a precision and a recall have not been
measured on real mail, and the rule errs towards a person looking (an "updated invoice" that prints an IBAN is
flagged). It does not authenticate the sender: a lookalike domain is the reason the rule exists, not something
it detects. It stops this server's actions; a tool of another plugin that a workflow calls on a flagged mail is
that workflow's to refuse (the work item's `fraud-risk` label says so).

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
- **A forward** is the same: its draft is born from `createForward` marked `forward:<action key>` (a reply's mark
  is the bare action key, so the two never collide), Sent Items then Drafts are searched for the mark before a
  draft is made. A tenant that refuses the mark at creation gets the documented sequence, as a reply does.
- **State writes** are idempotent PATCHes (`changed`/`written`/`closed: false` when nothing changes); with
  nothing to write they call nobody, and on a message that is gone they are a successful no-op.
- **A mail reply's draft is born marked**: one `createReply` carries the recipient (the sender, never the
  Reply-To, no Cc nor Bcc), the body and the action's property. Graph documents that call's `message` for
  its body only: a tenant that refuses the rest (`400`) gets the documented sequence — a bare
  `createReply`, an update of the draft, `send` — whose cut between the first two leaves an unmarked
  draft that is never sent.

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

- **Attachments' content**: never read nor downloaded; an item says `has_attachments`, and `classify_attachments`
  lists names, types and sizes; a person opens them.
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
`M365_DESK_FAKE=1` runs it on a seeded in-memory tenant (`fake.py`); with `M365_DESK_FAKE_SCENE=finance` the
mailbox is a finance mailbox's (an invoice that prints its IBAN, three frauds, a claim, a credit note, odd
attachments) and the fake enforces the two Exchange roles. The default tenant: Entra, Graph (the shared mailbox
with three messages — plain, HTML, already taken — and a Teams thread), the Bot Framework's keys (a test
issuer with its own RSA key) and the Bot Connector, which records replies. The platform runs the fake with
that variable and its token only (`fake` in `servers/desk.yaml`).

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
