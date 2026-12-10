---
id: connector.mcp.boondmanager
title: Connect BoondManager
applies_to: {connector: mcp/boondmanager}
audience: org_admin
version: 1
reviewed: 2026-12-09
vendor_docs:
  - {title: "BoondManager API documentation", url: "https://doc.boondmanager.com/api-externe/"}
egress: []
values: []
fields:
  read_engine: "`api` to read BoondManager's REST API, `postgres` to read a mirror of it"
  base_url: "`https://<your BoondManager host>/api`, without a trailing slash"
  client_token: "the organisation's clientToken (the API access)"
  client_key: "the organisation's clientKey (the API access)"
  validator_resource_id: "the BoondManager resource id of the validating user"
  daily_call_limit: "the most calls sent to BoondManager in a UTC day, 1 to 1999 (1000 when empty)"
  postgres_url: "the mirror's address as `http://<host>:<port>`, for the `postgres` engine only"
  postgres_database: "the mirror's database name, for the `postgres` engine only"
  postgres_user: "a read-only user of the mirror, for the `postgres` engine only"
  postgres_password: "that user's password, for the `postgres` engine only"
  postgres_schema: "the schema that holds the mirror's tables (`raw` when empty)"
  inactive_resource_states: "the state codes of people who are inactive, such as `0,5`"
  instance: "the name `get_provider` reports for this instance"
  entity: "the company this instance is bound to, reported by `get_provider`"
  pay_kinds: "optional, a JSON object of your advantage types' names to a kind of pay variable, such as `{\"Prime exceptionnelle\": \"bonus\"}`; empty to let the server classify by the words of the name"
---

## Before you start

This is the **BoondManager provider** of the `time-billing` plugin and of the `hr-admin` plugin: its server implements
`time-billing/time-billing@1`, the contract any time and billing server serves, and `hr-admin/hr-admin@1`, the contract
any HR administration server serves, so an agent that uses either profile works the same with this server as with any
other provider. Where your absences and pay variables live in BoondManager rather than in a separate HR product, it is
your HR provider. Install both plugins with it.

- **The server reaches BoondManager's REST API** with the organisation's API access (`clientToken`, `clientKey`) **and the
  API user token (`userToken`) of the member the call is made for**, and signs each call as BoondManager asks (the
  `X-Jwt-Client-Boondmanager` header). Writes always go this way. A call made for a person without their token is
  answered `not linked` and sends nothing; so is a call with no person (a schedule, a trigger): there is no
  organisation-level user token and no fallback.
- **Reads come from one of two engines**, your choice per instance. `api` reads BoondManager directly: always
  current, and every read is a call that counts against the ceiling. `postgres` reads a mirror of BoondManager
  that your own pipeline fills, with the schema written in the plugin's `PROFILE.md`, "The postgres engine": it
  sends nothing to BoondManager for a read, and is as fresh as the pipeline's last load.
- **BoondManager limits calls**: your deployment allows fewer than 2,000 a day for everything that reaches
  BoondManager. The server counts every call it sends, before sending it, and past `daily_call_limit` it answers
  `rate_limited` and sends nothing. The count lives in the server: a restart starts the day again, so leave a
  margin (the default is 1000). The `/healthz` of the server shows the day's count.
- **What BoondManager cannot say** is written in `PROFILE.md`, "What BoondManager cannot serve". In short:
  `list_deliveries` answers `not_supported` (BoondManager's deliveries are missions, not delivery notes);
  BoondManager decides on a whole expenses report, so an expense decision is served only for a report of one line
  (`not_supported` otherwise, nothing written); an order's days and rates are not served.
- **States and currencies are dictionaries of your BoondManager.** The server maps the usual codes; a code it does
  not know answers `not_supported`, naming it, rather than a guess. `inactive_resource_states` lists the state
  codes of people who no longer work for you (the default `0,5` is BoondManager's usual "off" and "leaving").
- The `boondmanager` and `time-billing` plugins installed in your organisation (Catalogue, **Plugins**). The
  server runs in the platform; there is nothing to host. A plugin that brings a server needs a second person's
  approval.
- **The HR profile is read only, and read from the REST API** (also with the `postgres` engine, whose mirror has no
  advantages or contracts table): `list_absences`, `list_movements` (arrivals and departures from the contracts' dates)
  and `list_pay_variables` (the advantages BoondManager shows as paid, one month at a time). BoondManager has **no
  bulk route** for them, so each costs **one call per person**: about as many calls as you have people, every time the
  server's one-minute hold has lapsed. Ask for one person (`person_id`) whenever you can, and keep `daily_call_limit`
  in mind. What it cannot say is written in `PROFILE.md`, "The HR profile": `list_leave_balances` is always
  `not_supported` (BoondManager's leave counters are not served); a pay variable's `state` is always `draft`, because
  BoondManager has no state (it means "not said", not "not final") and a `state` filter is `not_supported`; a
  movement has no contract type and no departure category; absences of `kind: parental` are `not_supported`. **It
  never returns a salary, a gross or net amount, a contract's pay, a bank detail or a medical detail**, even though
  BoondManager's contract carries pay: the server keeps only the contract's two dates.
- **No bank detail** is ever read or written, and nothing here pays, transfers, issues or sends an invoice: a
  draft invoice is a draft. The API user needs, and should be given, no right on bank details or payments.
- The fake is not a setting. An administrator cannot switch to it by typing a field: the platform runs it only for
  its own evaluations (the descriptor's `fake`), as a separate instance with no configuration and no network.

## At BoondManager

1. **A dedicated user**, named for what it is (for example `Tranibor integration`). Never a person's account:
   every validation and draft it makes is attributed to it. Note its **resource id** (the number in its
   resource's URL): this is `validator_resource_id`.
2. **The least rights that serve the profiles**: read on resources, projects, orders, invoices, activity reports,
   absences and expenses reports, **and, for the HR profile, on a resource's administrative tab (its contracts) and
   its paid advantages** (a missing right on those answers `backend_error … 403`, never an empty month); create and delete on **draft invoices**; the right to validate, reject and
   reopen **expenses reports** (and be a validator allowed on them). No administration right, no access to
   banking or payment data.
3. **An API access** (Settings, Security, API access, or your administrator's tool for it): it gives the
   `clientToken` and the `clientKey`, which an administrator copies into the matching fields of Tranibor once; the
   console never shows them again. **Each member** then types their own `userToken` once in Tranibor, My account >
   linked accounts (it is sealed and never shown again), and BoondManager decides what that member may read. Revoke
   a token at BoondManager if one leaks; an administrator can also delete a member's token in Tranibor.
4. If you chose `postgres`: create the mirror by the schema of `PROFILE.md`, load it with your pipeline, and a
   **read-only** database user for it (`SELECT` on that schema's tables and nothing else).

## Permissions

Every read of the profile is allowed by default. Its five writes (`create_invoice_draft`,
`discard_invoice_draft`, `validate_expense_line`, `reject_expense_line`, `reopen_expense_line`) always wait for a
person: the descriptor's `human_approval` is a floor an organisation can raise and never lower. Each write
carries the platform's `action_key`, so the same governed action replayed writes once, also after a restart (a
draft invoice carries the key in its information, where a replay finds it). A draft created by mistake is undone
by discarding it, a validation or a rejection by reopening the line.

## In Tranibor

1. Catalogue, **Plugins**, `boondmanager`, **Configure**.
2. Fill `read_engine`, `base_url`, `client_token`, `client_key` and `validator_resource_id`, and
   for `postgres` the mirror's four fields. Raise or lower `daily_call_limit` to what your deployment can spare.
   The server refuses to start on a `base_url` that is not https, that carries a credential, on a missing field,
   or on a limit of 2,000 or more, and says which in its log; it opens no connection until its first call.
3. For the HR profile, `pay_kinds` is optional: the server classifies an advantage by the words of its type's name
   (*prime*, *bonus*, *variable* a bonus; *avance*, *acompte* a bonus advance; *indemnité*, *titre restaurant*,
   *transport*, *mutuelle* an allowance; *frais* a flat fee; anything else `other`). Read a month once, look at the
   `other` ones, and list the names the server got wrong, with the kind you want.
4. `instance` and `entity` name this instance when you serve several companies: an agent reads `get_provider` to
   pick the one that serves the company it is asked about.

## Test it

Ask an agent that holds the connector to call `get_provider`, then `list_people` with a `name` you know: an
answer with people proves the URL and the three tokens (or the mirror). For the HR profile, ask `list_pay_variables`
for a month and a `person_id` you know was paid something: an answer with that person's advantages proves the API
user's right on the paid-advantages tab (the `403` message names it otherwise), and `list_movements` with the same
`person_id` proves the contracts. Then, with a person's approval,
`create_invoice_draft` on an invented small order and `discard_invoice_draft` for it: that proves the write
rights. Nothing is ever issued.

## When it fails

- `backend_error: … (401 or 403)`: a token is wrong or revoked, or the API user lacks a right; the message names the
  call. Check the three tokens, then the user's rights (step 2).
- `backend_error: … (403) on GET /resources/<id>/advantages` (or `/administrative`): the API user has no right on that
  tab. The HR reads refuse to read a missing right as "nothing paid": give the right at BoondManager, then ask again.
- `rate_limited: …`: the day's ceiling is reached, or BoondManager answered 429. Nothing was sent past the limit and
  nothing is retried. Reads of the `api` engine are the usual cause: move the reads to the `postgres` engine or
  raise the limit within what your deployment allows. The count restarts at midnight UTC.
- `not_supported: …`: the profile asked for what BoondManager has no honest equivalent of (deliveries, a decision
  on a report of several lines, a state or currency code the server does not know). Nothing was written.
- `conflict: draft_exists …`: the order already has a draft for that period; use or discard it.
  `conflict: order_closed`, `not_a_draft`, `not_submitted`: the record is not in a state that allows the write.
- `refused: …`: the call broke a rule of the profile (a bank detail, a malformed date, a missing `action_key`).
  Nothing reached BoondManager.
- `backend_error: the mirror could not be reached`: the `postgres_url`, the network or the mirror. A missing table
  is named in the message.
