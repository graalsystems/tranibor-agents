---
id: connector.mcp.trica
title: Connect trica's service desk
applies_to: {connector: mcp/mcp, preset: trica}
audience: org_admin
version: 1
reviewed: 2026-12-24
vendor_docs:
  - {title: "MCP specification: transports (Streamable HTTP)", url: "https://modelcontextprotocol.io/specification/2025-06-18/basic/transports"}
  - {title: "RFC 8693: OAuth 2.0 Token Exchange", url: "https://www.rfc-editor.org/rfc/rfc8693"}
egress: ["the host of trica"]
fields:
  url: "the desk door, https, e.g. https://trica.example.com/mcp/desk (the inventory door is /mcp)"
  auth_scheme: "bearer"
  token: "a trica machine token of scope desk, typed once"
  confirm_argument: "confirm"
---

## Before you start

trica serves its own MCP server, so this plugin ships none. You connect it with the generic **MCP** connector.
The service desk door `/mcp/desk` needs a trica release that has it, with the desk module on; a module that is
off answers 404.

You need:

- an organisation administrator of Tranibor, who declares the connectors;
- an administrator of trica, who issues the machine token and configures the desk's webhooks;
- for the assistant: trica and Tranibor on the same identity provider, so that a person's token can be
  exchanged for one trica accepts.

The plugin was written against the definitions `trica mcp tools --json` gives. Run it on your release and
compare before opening tools: a definition that differs closes its tool.

## At trica

1. **Accept the audience.** Add the audience of the exchanged token (here `trica-mcp`) to trica's
   `mcp.audiences`. trica accepts it on its MCP doors only, never on its REST API.
2. **Issue the machine token** for the agents' runs: scope `desk` only, with an expiry, with the role that
   lets it use the desk. Such a token works on `/mcp/desk` and nowhere else, and never decides an approval.
3. **Let agents work the purchase types.** In the desk definitions, give each request type the clerk handles
   `agents: {mode: analysis}`. An agent sees no ticket of a type left at `none`, the default.
4. **Configure the webhooks** after the Tranibor trigger exists (see below), in trica's `desk.webhooks`.

## Permissions

The tools of `trica-desk`, and how to open each:

| Tool | Open as | Used by |
|:--|:--|:--|
| `desk_whoami`, `desk_list_request_types`, `desk_describe_request_type`, `desk_lookup_options`, `desk_search_tickets`, `desk_get_ticket` | allowed (reads) | the assistant; the clerk reads the ticket, its type and the search |
| `desk_add_comment` | allowed, with `platform_arguments: [action_key]` | the clerk's internal note |
| `desk_open_ticket` | allowed, with `platform_arguments: [action_key]` | the assistant only, each call confirmed by the person |

- Tools are born forbidden, and close again when their definition changes.
- `desk_open_ticket` must be `allowed`: the gate is the person's confirmation in the conversation, and the
  assistant is not offered a write whose policy is `approval`. No agent of a workflow holds it.
- `desk_add_comment` is an internal note the requester never sees. If you open it as `approval` instead, every
  note waits in Approvals; that approves a note, never a purchase.
- No tool approves, rejects, cancels or sends: those stay with people, in trica.

## In Tranibor

### The connector `trica-desk`

1. Administration, **Connectors**, **Declare**: capability **MCP**, type **MCP server**, name **`trica-desk`**
   exactly.
2. `url`: `https://trica.example.com/mcp/desk`; `auth_scheme`: `bearer`; `token`: the machine token of scope
   `desk` (sealed in Tranibor, stored nowhere else).
3. `confirm_argument`: `confirm`. With it, a write is previewed while it is false, and applied once the person
   confirms.
4. In the connector's configuration (by the API), add the identities: the runs call with the token above, the
   assistant calls as the person who talks.

```yaml
url: https://trica.example.com/mcp/desk
auth_scheme: bearer
confirm_argument: confirm
identity_modes: [service, user_exchange]
token_exchange: {audience: trica-mcp}
```

The deployment must allow that audience in `TRANIBOR_TOKEN_EXCHANGE_AUDIENCES`.

5. Allow the host, press **Discover**, open the tools of the table above, and set the `platform_arguments` of
   the two writes. Turn the connector on for the project.

### The connector `trica` (optional)

For reading the inventory: name **`trica`**, `url` `https://trica.example.com/mcp`, a read-only token or the
same token exchange, and only read tools opened. Nothing in this plugin calls it.

### The project

Create a project from the template **Service desk · notes on purchases** (`trica-purchases`): its tracker is
Tranibor's own. Put the people who take over a failed run in the group `desk-team`.

### The HTTP trigger

A template cannot ship a trigger. In the project, **Settings › Connections**, card **Triggers**, add:

```json
{
  "name": "desk-tickets",
  "title": "{/ticket/key} {/phase}",
  "body": "Ticket {/ticket/key} ({/ticket/type}), phase {/phase}. Read it with the desk tools.",
  "key": "/run_key",
  "labels": ["phase:{/phase}", "type:{/ticket/type}"],
  "fields": { "ticket": "/ticket/key", "ticket_type": "/ticket/type", "phase": "/phase" },
  "when": { "/phase": ["created", "approved"] },
  "auth": "token"
}
```

`run_key` is `<ticket key>:<phase>`: one work item per ticket and step. A repeated key restarts a finished
work item and answers `already_open` while it runs. No ticket text is mapped: the agent reads the ticket
itself.

Create the token (it starts with `chtrg_`, shown once) and give trica the URL
`https://tranibor.example.com/api/v1/webhooks/triggers/<org>/<project>/desk-tickets` with
`Authorization: Bearer <token>`: one entry of `desk.webhooks`, with `auth: bearer`, the token read from a
secret file, and the purchase request types only. A trigger can instead ask for a signature
(`"auth": "signature"`): the sender then puts `X-Tranibor-Signature: sha256=<HMAC-SHA256 of the raw body>`,
keyed by the signing secret shown with the token, and no bearer token; trica's side is then `auth: hmac`
with that header.

### The assistant

Install **Service desk** (`desk-intake`): name its owners and audience, then bind both of its needs, `desk`
(reads) and `desk_filing` (the write), to `trica-desk`. Both act as the person.

## Test it

- **Discover** lists the desk tools: the URL and the token are right.
- Call `desk_whoami` from the connector's page: it answers a machine.
- Ask the assistant which requests can be filed, then file a test one: the preview must show who would
  approve, and nothing exists in trica until you confirm.
- File a test purchase in trica: a work item `desk-purchase-review` opens and one internal note appears on
  the ticket. Approve it in trica: a second work item writes the hand-off note.

## When it fails

- `404` at **Discover**: the desk module is off, or the URL lacks `/mcp/desk`.
- `401` or `403`: the token is wrong or expired, or it is not of scope `desk`.
- The assistant says it cannot reach the source under your identity: the audience is not allowed in
  Tranibor, not accepted by trica, or your sign-in gives no token to exchange.
- No work item on a new ticket: read the project's **Received events**; `401` is a wrong trigger token,
  `409` an external tracker, `ignored` a phase the trigger does not take.
- The note is refused as stale: the ticket changed while the run read it; replay the step.
- A tool closed again after a trica upgrade: its definition changed. Read the release notes, then reopen it.
