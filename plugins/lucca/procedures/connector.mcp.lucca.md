---
id: connector.mcp.lucca
title: Connect a firm's HR administration in Lucca
applies_to: {connector: mcp/lucca}
audience: org_admin
version: 1
reviewed: 2026-12-06
vendor_docs:
  - {title: "Lucca API: authentication (client credentials)", url: "https://developers.luccasoftware.com/documentation/using-api/authentication"}
  - {title: "Lucca API: OAuth scopes", url: "https://developers.luccasoftware.com/api-reference/latest/oauth-scopes"}
  - {title: "Lucca API: paging", url: "https://developers.luccasoftware.com/documentation/using-api/paging"}
  - {title: "Lucca API: filtering", url: "https://developers.luccasoftware.com/documentation/using-api/filtering"}
  - {title: "Lucca API: list employees", url: "https://developers.luccasoftware.com/api-reference/latest/employees/get-employees"}
  - {title: "Lucca API: list employments", url: "https://developers.luccasoftware.com/api-reference/latest/employments/get-employments"}
  - {title: "Lucca API: list legal entities", url: "https://developers.luccasoftware.com/api-reference/latest/organization/get-legal-entities"}
  - {title: "Legacy Absences API: list leaves", url: "https://developers.luccasoftware.com/api-reference/legacy/timmi-absences/leaves/list-leaves"}
  - {title: "Legacy Absences API: syncing leaves", url: "https://developers.luccasoftware.com/api-reference/legacy/timmi-absences/guides/syncing-leaves"}
  - {title: "Legacy APIs: authentication (API key)", url: "https://developers.luccasoftware.com/api-reference/legacy/authentication"}
egress: ["<account>.ilucca.net", "accounts.world.luccasoftware.com"]
fields:
  url: "the account's address, https://<account>.ilucca.net (or ilucca-test, ilucca-demo, .ch, or a sandbox), no path"
  token_url: "leave the default, https://accounts.world.luccasoftware.com/connect/token"
  client_id: "the client id of the client application of step 1"
  client_secret: "its secret, typed once"
  api_key: "the API key of step 2, typed once"
  entities: "the legal entities this instance serves, by id; empty for every entity the credentials reach"
  leave_kinds: "only if a leave account is misread: its name mapped to a kind, e.g. {\"Congé enfant malade\": \"other\"}"
---

## Before you start

This is the **Lucca provider** of the `hr-admin` plugin: its server, `lucca`, implements the profile
`hr-admin/hr-admin@1` from a firm's HR administration kept in Lucca. The agents that use the profile name the profile
and never the provider. Install both plugins in your organisation (Catalogue, **Plugins**): `hr-admin` first, then
`lucca`, which requires it. The server runs in the platform; there is nothing to host. A plugin that brings a server
waits for a second administrator's approval.

You also need:

- An administrator of the Lucca account, who can create a client application (Integration keys) and an API key.
- To know which legal entities the instance serves. One instance can serve several (a French company and its
  Belgian subsidiary on one Lucca account); two Lucca accounts are two instances.
- Lucca serves what the profile reads through **two APIs**, so the server needs **two credentials**: the Lucca API
  (employees, contracts, job positions, legal entities) authenticates a client application with OAuth client
  credentials; leaves exist only in the legacy Absences API, whose only documented authentication is an API key.
- This procedure was written from Lucca's public developer documentation (the pages under "Vendor documentation",
  read on 2026-12-06) and proven against a fake built from them. It has **not** been run against a real account:
  see "What is not confirmed".
- The data is personal data about employees. Run the agents that read it isolated, on a model hosted where your
  policy requires: the deployment decides that, not the plugin.

## At Lucca

1. **A client application with read scopes only.** In the account, `/identity/admin/integration-keys`, create a
   client application for the connector (for example `tranibor-hr-admin`). Give it these five scopes and no other:
   `employees.readonly`, `employments.readonly`, `job-positions.readonly`, `departments.readonly`,
   `legal-entities.readonly`. Give it access to the business establishments of the legal entities the instance
   serves, and to no other. Copy its client id and its secret.
2. **An API key for the absences, reading only.** In the account's API keys, create a key for the connector whose
   role grants **reading the leaves** of the same population, and nothing else (no approval, no cancellation, no
   import). To check what the key may do, `GET /api/v3/foreignapppermissionslookups?fields=UniqueOperationId` with
   it lists its operations.
3. **Note the expiry** of the secret and of the key, if Lucca gives them one, so that they are rotated before.

## Permissions

- Reads, through the client application: employees (name, work e-mail, status), their current employment (legal
  entity, start and end dates) and job position (job title, department, manager), every employment's dates (for
  arrivals and departures), the legal entities' names and countries.
- Reads, through the API key: the leaves, as Lucca keeps them, one record per half-day: date, morning or afternoon,
  leave account, leave period (owner, confirmed), active or deleted.
- Never: any write, any approval, any import; no pay, no bank detail, no identification or employee number, no birth
  day, no phone, no personal record (the scope `employee-personal-records.readonly` is not asked), no leave comment,
  no sick-leave certificate. A leave account's name is read to know the kind and never returned.

The scopes and the key's role above are the rights; credentials with more are refused nothing by the server, but
have more than it needs.

### What each tool reads

| Tool | Lucca | Mapped | Not available |
|:--|:--|:--|:--|
| `get_provider` | `GET /lucca-api/legal-entities` (not archived) | id, `legalName`, country (ISO alpha-3 turned alpha-2) | a country outside the server's table: `null` |
| `list_employees`, `get_employee` | `GET /lucca-api/employees` (`include=embedded`: the applicable employment, job position and department) | name, work e-mail, legal entity, department, job title, manager, contract start and end, status (`deactivated` → departed) | |
| `list_leaves` | `GET /api/v3/leaves` (`date=between,…` the month, `leavePeriod.ownerId`), with the API key | one leave per leave period and leave account: first and last day in the month, starts in the afternoon, ends at noon, days (half a day per half-day record), kind from the account's name, state (confirmed → approved, not yet → requested, deleted → cancelled) | `refused`: Lucca keeps a refused leave as a deleted one, so it reads `cancelled`. A leave that crosses the month is cut at it (its days are the month's) |
| `list_leave_balances` | none | | **not supported**: no read of balances is documented in either API; it answers `not_supported` |
| `list_movements` | `GET /lucca-api/employments` (`start.date.between`, `end.date.between`), then the employees | a contract that starts (arrival) or ends (departure) between the two days; a change of contract with no gap is neither | |

Listings walk Lucca's pages (`page` cursor and `links.next` for the Lucca API, `paging` for the Absences API) and send
the same filters with every page. The kind of a leave comes from built-in rules on the account's name (French,
English, Dutch, German words: `Congés payés` → paid_leave, `RTT` → reduced_hours, `Maladie` → sick_leave, `Sans
solde` → unpaid_leave, `Paternité` → parental_leave, anything else → other); `leave_kinds` corrects a name they
misread.

## In Tranibor

Install or configure the plugin and fill the connector:

| Field | Value |
|:--|:--|
| `url` | the account's address, e.g. `https://boreal-conseil.ilucca.net` |
| `token_url` | leave the default (Lucca's token endpoint, the same for every account) |
| `client_id`, `client_secret` | from step 1 (the secret is sealed, never shown again) |
| `api_key` | from step 2 (sealed) |
| `entities` | the legal entities' ids, or empty; `get_provider` lists the ids the credentials reach |
| `leave_kinds` | empty, unless a leave account is misread (below) |

An instance names itself with its connector name (`get_provider` answers it), for example `lucca-boreal`.

## Test it

The plugin's tests run every tool against the server's fake (an invented firm, December 2026: a paid leave, a sick
leave, an afternoon half-day, a leave ending at noon, a leave started the month before, a cancelled one, an upcoming
arrival, a departure and a change of contract).

1. Ask the connector for `get_provider`: it lists the legal entities of `entities` (or every one reached).
2. `list_employees`: the people match Lucca's directory, with their department, job title and manager.
3. `list_leaves` for last month: the leaves, their kinds and their days match the absences planning. Read the kinds:
   a leave account read wrong is fixed with `leave_kinds`.
4. `list_movements` over the next month: the arrivals and departures match Lucca's.
5. `list_leave_balances` answers `not_supported`, as said above.

Nothing here writes: there is no first real write to watch.

### What is not confirmed

Not found in Lucca's documentation, or found contradicted, so not confirmed; the server's code says the same:

- That an employee's id in the Lucca API is the user id the Absences API names as a leave's owner
  (`leavePeriod.ownerId`). The server assumes it (both are Lucca's user id); a test account confirms it with step 3.
- That `GET /api/v3/leaves` without `isActive` returns the active half-days only (pending and confirmed), and with
  `isActive=false` the deleted ones; and that `fields=` takes the bracket form `leavePeriod[id,ownerId,isConfirmed]`.
- That `include=embedded` on the employees brings the employment, the job position and the department, keyed by type
  then id; and that `GET /lucca-api/employees/{id}?include=embedded` carries the same `embedded`.
- An hour-based leave (its duration in `value`): counted as its half-days, not as hours.
- Whether the API key and the client application see the same population: the server bounds leaves by the
  employees of `entities` read through the client application.

## When it fails

| Symptom | Cause | What to do |
|:--|:--|:--|
| `backend_error: Lucca refused the client application's credentials …` | a wrong client id or secret, or a scope missing from the application | check step 1: the five scopes, the secret |
| `backend_error: the credentials of the Lucca API lack a scope or a role` | a scope is missing (403) | add the scope the message names |
| `backend_error: Lucca refused the credentials of the Absences API key` | a wrong or revoked API key | create a new key (step 2) and put it in `api_key` |
| `backend_error: the credentials of the Absences API key lack a scope or a role` | the key's role does not read the leaves | give its role the read of the leaves |
| `refused: the legal entity … is not one this instance serves` | `entity_id` outside `entities` | use the instance that serves it (`get_provider` on each) |
| a leave of the wrong kind | its account's name is misread | map the name in `leave_kinds` |
| `not_supported` on `list_leave_balances` | Lucca serves no read of balances | read them in Lucca or from the payroll provider |

### Later: rotate or revoke

- To stop the connector at once: in Tranibor, delete the instance or uninstall `lucca`, then delete the client
  application and the API key in Lucca.
- To rotate: create a new secret (or key), put it in the connector, then delete the old one.

The server reaches the account's host and `accounts.world.luccasoftware.com` only.
