---
id: connector.mcp.mcp.lacydon
title: Connect Lacydon, the graal Data Platform, as the compute connector
applies_to: {connector: mcp/mcp, preset: lacydon}
audience: org_admin
version: 1
reviewed: 2026-12-08
vendor_docs:
  - {title: "RFC 6749 §4.4: Client Credentials Grant", url: "https://www.rfc-editor.org/rfc/rfc6749#section-4.4"}
  - {title: "MCP specification: transports (Streamable HTTP)", url: "https://modelcontextprotocol.io/specification/2025-06-18/basic/transports"}
egress: ["the host of Lacydon's MCP server", "the host of the tenant's Keycloak (the token endpoint)"]
fields:
  url: "the tenant's MCP endpoint, https, e.g. https://mcp.graal.systems/t/<tenant>/mcp"
  auth_scheme: "oauth_client_credentials"
  token_url: "the tenant's Keycloak token endpoint: https://<identity host>/realms/<realm>/protocol/openid-connect/token"
  client_id: "the id of the Lacydon Application created in step 1 (its client id, not its internal remote id)"
  client_secret: "the Application's secret, shown once at creation, typed once"
  scope: "not needed: leave empty"
  audience: "not needed: leave empty"
---

## Before you start

This is the **Lacydon side** of the `data-compute` plugin. `data-compute` carries the agents, the skill and the
`compute-offload` template, which name a connector `compute` and no platform; this page connects Lacydon (the
open-source core of the graal Data Platform) as that connector. Install both plugins in your organisation
(Catalogue, **Plugins**): `data-compute` first, then `data-compute-lacydon`, which requires it. Neither runs a
server: Lacydon runs its own MCP server, and Tranibor reaches it with the generic **MCP** connector.

You need:

- A Lacydon tenant and a user of it who may create an Application, and a Project Owner or Tenant Administrator
  of the project the computations will run in (to restrict the Application to it) and a Tenant Administrator (to
  give it an agent policy).
- The **MCP server's address** for the tenant, over https (a hosted tenant: `https://mcp.graal.systems/t/<tenant>/mcp`;
  self-hosted: the public URL your operator gave `GRAAL_MCP_PUBLIC_URL`), and the tenant's **realm**.
- A Tranibor organisation administrator, who declares the connector.
- Everything below was written from Lacydon's own documentation (the MCP server's README, section "A third-party
  MCP client restricted to a project") and its tool definitions. It has **not** been run against a live
  Lacydon: see "What is not confirmed".

## At Lacydon

Lacydon's MCP server accepts a bearer token from the tenant's Keycloak and acts with that token's rights. Give
Tranibor an **Application** (a confidential OAuth client with the `client_credentials` grant) that can do one
thing: run computations in **one project**.

1. **Create the Application.** In the console, or `POST /api/v1/applications` with
   `{"name": "tranibor-compute", "description": "Tranibor workflows"}`. The answer holds `id` (the `client_id`
   to use) and `remote_application_secret`, the secret, **returned at creation only**. The Application is born with
   no right at all.
2. **Restrict it to the project.** Assign it a role on that one project: *Project Contributor* (to create jobs
   and run them), through `POST /api/v1/assignments` with `principal_type: client`, `principal_id` the
   Application's `id`, `resource_type: project`, `resource_id` the project. Do not assign a tenant role.
3. **Give it an agent policy** (`POST /api/v1/agent-policies`): `allowed_projects` the same project, and
   `allowed_operations` the operations the tools below call (`find*` for the reads, `createJobForProject`,
   `createRunForJob`, and `updateRun` only if you open `cancel_run`), and a `max_requests_per_hour` that fits
   polling (see "Permissions"). Outside the project Lacydon answers `403 AGENT_PROJECT_NOT_ALLOWED` before it
   checks any role. To require a person's approval for a write, list its operation in `approval_operations`:
   the write then answers *pending approval*, runs nothing, and the work item waits (see "Permissions").
4. **`cancel_run` is off unless the operator turned it on.** Lacydon registers its destructive tools only when
   the MCP server starts with `GRAAL_MCP_ALLOW_DESTRUCTIVE=1`. Without it `cancel_run` is not served, and the
   submit agent simply cannot cancel (a person stops a run in the console). The server **refuses to start** with
   that variable when it is exposed (SEC-14: it listens off the loopback, or a public name is in
   `GRAAL_MCP_ALLOWED_HOSTS`), so a server deployed under its own domain never serves `cancel_run`: leave it closed
   in Tranibor, and the budget check of the submit agent can only stop at saying so in its notes. Proven on a
   local, non-exposed server (loopback listener behind a raw TCP forwarder, the `Host` header untouched): the
   run was stopped (status `killed`, which the wait step reads as `cancelled`).

## Permissions

Declare the connector, **Discover**, then open **only** these tools. Tools are born closed in Tranibor, and a
tool you leave closed is refused to the agents and to the wait job alike.

| Tool | Open as | Used by |
|:--|:--|:--|
| `list_instance_types`, `list_runtimes` | allowed | the submit agent (sizing) |
| `get_job`, `get_run` | allowed | the submit agent; `get_run` is also the wait job's only call |
| `get_run_logs`, `get_run_report`, `list_run_files`, `read_run_file` | allowed | the analyst (report and triage) |
| `query_sql` | allowed | the analyst (aggregates only; Lacydon's own SQL guard decides what it may read) |
| `create_job`, `run_job` | write (governed) | the submit agent |
| `cancel_run` | write (governed) | the submit agent, for a run it just started that breaks the budget |

Everything else stays **closed**. In particular never open `decide_workflow_step` (it would let an agent decide a
human approval of a Lacydon workflow), the other write tools, or any tool that deletes.

- A write in Tranibor is a governed action (journaled, done once). Lacydon may in addition hold it for its own
  approval: the call then returns `pending_approval` and **nothing has run**. The plugin's agent reports exactly
  that (`approval_pending`), the work item waits, and after the person approves in the Lacydon console the same
  call is replayed with the approval id. A Tranibor approval does not replace Lacydon's, and the reverse.
- The wait job polls `get_run` with backoff (5 s, doubling to 2 minutes): about 30 calls an hour for a long run,
  about 250 over the longest wait (7 h 50 min). Size `max_requests_per_hour` for it, and for the agents' own
  calls. Tranibor can also cap the tool calls of a run (the policy's `budgets.tool_calls_per_run`, unset by
  default): the wait job is one run, so a cap below 300 would end it.
- **Prices and the cost cap.** `list_instance_types` gives each type `price_per_minute` (one minute of one
  instance, excluding VAT, in `price_currency`, EUR on a hosted tenant): the very figure the agent policy's cost
  cap (`compute_limits`) estimates with, read from the price grid (`/prices`, product type `INSTANCE`, monthly
  price / 43,200). The submit agent sizes its worst case with it. A type with no price in the grid answers
  `price_per_minute: null`: under a cost cap a run on it is refused (`AGENT_RUN_COST_UNKNOWN`), so post a price
  for every type the agent may use. A Lacydon older than graalsystems/lacydon#1042 gives no price at all: the
  agent then needs a price in the request, or stops and asks.
- **A refusal names its rule.** A write the agent policy refuses answers an `AGENT_*` code and a reason
  (`AGENT_JOB_TYPE_NOT_ALLOWED`, `AGENT_INSTANCE_TYPE_NOT_ALLOWED`, `AGENT_RUN_COST_EXCEEDED`, ...). A Tranibor
  core from 0.30.11 carries both into the action's error (graalsystems/tranibor#2826), so the agent reads them
  and does not repeat the same call; an older core says only that the server answered with an error.
- `list_runtimes` lists custom runtime images: it is empty on a tenant that has none, which is normal, since a
  `bash` or `python` job needs none.
- The Application's token lasts what the realm says (5 minutes by default): Tranibor fetches a new one when the
  server answers 401.

## In Tranibor

1. Administration, **Connectors**, **Declare**: capability **MCP**, type **MCP server**, and the name
   **`compute`** exactly: the plugin's agents and its wait job call `compute__<tool>`.
2. `url`: the tenant's MCP endpoint.
3. `auth_scheme`: **`oauth_client_credentials`**.
4. `token_url`: `https://<identity host>/realms/<realm>/protocol/openid-connect/token`. The realm reads without a
   token: `GET <api>/tenants/<tenant>?attribute=realm`.
5. `client_id`: the Application's `id`. `client_secret`: its secret, in the password field (sealed, shown once;
   **Replace** rotates it). Leave `scope` and `audience` empty.
6. Allow the two hosts when asked: the MCP server's and the identity host's.
7. Press **Discover**, then open the tools of the table above, one by one.
8. Give the people who file the requests a project of Tranibor that uses the `compute-offload` template, and
   fill `project_id` (the Lacydon project) in each request.

## Test it

**Discover** asks the MCP server for its tools: a list proves the URL, the token endpoint, the client and its
secret. Then call `list_instance_types` from the connector's page: a list of sizes proves the Application can
read the platform. A read of another project must answer a refusal, not data: that proves the restriction.

To try a workflow without spending, ask for a tiny computation (a `bash` job that prints a line) on the smallest
instance type, with a budget of a dollar.

## When it fails

- `401` or `403` at **Discover**: the secret is wrong or rotated, the Application is revoked
  (`403 AGENT_REVOKED`), or the token endpoint belongs to another realm.
- `403 AGENT_PROJECT_NOT_ALLOWED` on a call: the request's `project_id` is not the one the Application is
  restricted to. Fix the request.
- `403` naming an operation: the agent policy's `allowed_operations` lacks it (step 3).
- A tool is missing from the list, or `cancel_run` is absent: the MCP server hides destructive tools unless it
  starts with `GRAAL_MCP_ALLOW_DESTRUCTIVE=1`.
- "egress refused" naming a host: the organisation has not opened the MCP server's or the identity host's.
- The submit step says the run is held: Lacydon wants an approval (its approvals screen). Approve, then confirm
  in the work item.
- The wait step fails with "get_run refused by the platform": the tool is closed on the connector, or closed for
  this project's groups. Open it.

### Found by a local run against a real Lacydon

Run end to end (connector, broker, MCP server, k3d run, wait step); what a first setup trips on:

- The Application's agent policy must allow `create_job`, `run_job`, `get_run`, `list_runs`, `get_getLogs`,
  `getRunReport` and `getRunFiles` if the report reads them, and its `allowed_projects`.
- The tenant needs an identity (`IDENTITY_NOT_USABLE` otherwise) with the Identity User role on it, and the
  Application needs Infrastructure Reader to run a job (`403 /infrastructure/read`).
- The run image must not run as root (`runAsNonRoot` error otherwise); the runtime and toolbox images must be set
  on the API (`501` otherwise).
- Lacydon names a finished run `complete`, not `succeeded`: the wait step maps both to `succeeded`.
- `get_run_logs` answers `400 TENANT_CONFIGURATION_ERROR` while the tenant has no object storage (no `projects`
  bucket): provision it (`POST /tenants/{id}/storage`, platform administrator); the logs then read through the
  connector (247 lines of a 60 s run, read by the report step).
- `external_ref` (the work item key) is on `get_run` and in the audit (`GET /audit/actions?external_ref=`).

### What is not confirmed

Run locally against a live Lacydon and Keycloak (see above); not run against a hosted one. The answers the plugin
reads (a run's `status`, `created` and `updated`; the `pending_approval` result; the instance types' fields, their
`price_per_minute` included) are Lacydon's documented and tested shapes, played here only against a scripted fake.
A run's cost is not an MCP answer today, so the report states the run's duration, not its money.
