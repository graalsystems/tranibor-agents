---
id: connector.mcp.boondmanager
title: Connect BoondManager
applies_to: {connector: mcp/boondmanager}
audience: org_admin
version: 3
reviewed: 2026-12-25
vendor_docs:
  - {title: "BoondManager API documentation", url: "https://doc.boondmanager.com/api-externe/"}
egress: []
values: []
fields:
  base_url: "`https://<your BoondManager host>/api`, without a trailing slash"
  client_token: "the organisation's clientToken (the API access)"
  client_key: "the organisation's clientKey (the API access)"
  validator_resource_id: "optional: the BoondManager resource id of the person who validates expenses reports"
  daily_call_limit: "the most calls sent to BoondManager in a UTC day, 1 to 1999 (1000 when empty)"
  daily_call_share_per_person: "optional, 1 to 100: the percentage of daily_call_limit one person may spend in a day (empty: no share)"
  inactive_resource_states: "the state codes of people who are inactive, such as `0,5`"
  instance: "the name `get_provider` reports for this instance"
  entity: "the company this instance is bound to, reported by `get_provider`"
  pay_kinds: "optional, a JSON object of your advantage types' names to a kind of pay variable, such as `{\"Prime exceptionnelle\": \"bonus\"}`; empty to let the server classify by the words of the name"
  opportunity_outcomes: "optional, a JSON object of your opportunity state codes to open, won, lost or abandoned, such as `{\"1\": \"won\", \"2\": \"lost\", \"9\": \"abandoned\"}`; empty, 1 is won, 2 is lost and the rest is open"
  verify_member_identity: "whether a member's token must be their own (false when empty); needed before any type is open to writing"
  serve_pay_variables: "whether `list_pay_variables` answers (true when empty)"
  writable_record_types: "the types to open to writing, such as `company,contact,opportunity`; empty, the generic tools only read"
  sensitive_data: "the sensitive families to open, such as `activity_reports,absences`; empty, none is even read"
  allow_delete: "whether the records of those types may be deleted (false when empty)"
  confirm_argument: "`confirm`, needed before any type is open to writing: a write is first asked what it would do, and no card is made when that fails"
---

## Before you start

This is the **BoondManager provider** of the `time-billing` plugin, of the `hr-admin` plugin, of the `crm` plugin, of
the `expenses` plugin and of the `purchases` plugin: its server implements `time-billing/time-billing@1`, the contract any time and billing server serves, `hr-admin/hr-admin@1`, the
contract any HR administration server serves, `crm/crm@1`, the contract any CRM serves, `expenses/expenses@1`, the
contract a sync records expense lines through, and `purchases/purchases@1`, the contract a sync records the months of a
business card through, so an agent or an automation that uses any of these profiles works the same with this server as
with any other provider. Where your absences and pay variables live in BoondManager rather than in a separate HR
product, it is your HR provider. Install the five plugins with it.

- **The server reaches BoondManager's REST API** with the organisation's API access (`clientToken`, `clientKey`) **and the
  API user token (`userToken`) of the member the call is made for**, and signs each call as BoondManager asks (the
  `X-Jwt-Client-Boondmanager` header). Writes always go this way. A call made for a person without their token is
  answered `not linked` and sends nothing; so is a call with no person (a schedule, a trigger): there is no
  organisation-level user token and no fallback.
- **Reads are always current**: each one is a call to BoondManager and counts against the ceiling.
- **BoondManager limits calls**: your deployment allows fewer than 2,000 a day for everything that reaches
  BoondManager. The server counts every call it sends, before sending it, and past `daily_call_limit` it answers
  `rate_limited` and sends nothing. The count lives in the server: a restart starts the day again, so leave a
  margin (the default is 1000). The `/healthz` of the server shows the day's count.
- **One person can spend the whole day's calls**, and then nobody else reads or writes until 00:00 UTC. Set
  `daily_call_share_per_person` (for instance 20) to stop that. It is a ceiling for each person, not a reserve: enough
  people at their ceiling still spend the total.
- **What BoondManager cannot say** is written in `PROFILE.md`, "What BoondManager cannot serve". In short:
  `list_deliveries` answers `not_supported` (BoondManager's deliveries are missions, not delivery notes);
  BoondManager decides on a whole expenses report, so an expense decision is served only for a report of one line
  (`not_supported` otherwise, nothing written); an order's days and rates are not served.
- **States and currencies are dictionaries of your BoondManager.** The server maps the usual codes; a code it does
  not know answers `not_supported`, naming it, rather than a guess. `inactive_resource_states` lists the state
  codes of people who no longer work for you (the default `0,5` is BoondManager's usual "off" and "leaving").
- The `boondmanager`, `time-billing`, `hr-admin`, `crm`, `expenses` and `purchases` plugins installed in your organisation (Catalogue, **Plugins**). The
  server runs in the platform; there is nothing to host. A plugin that brings a server needs a second person's
  approval.
- **The HR profile is read only**: `list_absences`, `list_movements` (arrivals and departures from the contracts' dates) and
  `list_pay_variables` (the advantages BoondManager shows as paid, one month at a time). BoondManager has **no
  bulk route** for them, so each costs **one call per person**: about as many calls as you have people, every time the
  server's one-minute hold has lapsed. Asked for everyone, the two last answer `not_supported` when you have more people than
  a quarter of `daily_call_limit` (250 at the default): ask for one person (`person_id`). What it cannot say is written in `PROFILE.md`, "The HR profile": `list_leave_balances` is always
  `not_supported` (BoondManager's leave counters are not served); a pay variable's `state` is always `draft`, because
  BoondManager has no state (it means "not said", not "not final") and a `state` filter is `not_supported`; a
  movement has no contract type and no departure category; absences of `kind: parental` are `not_supported`. **It
  never returns a salary, a gross or net amount, a contract's pay, a bank detail or a medical detail**, even though
  BoondManager's contract carries pay: the server keeps only the contract's two dates.
- **The CRM profile** reads companies, contacts, opportunities and the history of actions, and logs an action (a
  call, a meeting report) on a contact or an opportunity under the calling member's name. A contact is answered with a
  name, a job title, a department and the work e-mail, never a phone, another e-mail, a town or a social network.
  BoondManager keeps the actions of candidates and resources in the same table: the server reads only the actions on
  a contact or an opportunity, and the action kinds of those two. Statuses, stages and action kinds are your
  dictionary, answered with your labels; `opportunity_outcomes` says which stages are won, lost or abandoned.
- **Expense lines a sync records** (`expenses/expenses@1`, since 0.7.0): `list_expense_types` reads the expense types
  of the person's agency (`GET /resources/{id}`, then `GET /agencies/{id}/activity-expenses`), and
  `record_card_expenses`, always under a person's approval, adds lines to that person's expense report of a month
  (`POST /expenses-reports` when there is none), each line once: the line's id in its source is written first in its
  title, `[source:<id>] <title>`, and read back before any write, so a line proposed again is `already_there`. A line
  is an `internal` expense with no project, not rebilled; a report the person submitted is never changed. **Not proven
  against a real BoondManager, from its public OpenAPI only**: that `PUT /expenses-reports/{id}` replaces the
  report's whole `actualExpenses` (the server re-reads the report just before, sends every line back with its id, and
  re-reads after: a line or a receipt that did not survive is a `backend_error`, never a silent success), the length a
  title may have, that `tax` is the VAT amount (not a rate), and receipts, which are not sent (attach them in
  BoondManager). Try it on a test person first (below).
- **A business card's months** (`purchases/purchases@1`, since 0.9.0), the ADV team's convention: each card has ONE
  purchase a year (`CB <entity> <initials> <year>`, a monthly subscription BoondManager generates twelve payments
  for), and each month's payment is filled in with the month's total, a "paid" state, `NA` as its number, the day it
  is done and one PDF. `get_purchase_settings` reads your codes (`/application/dictionary`, `/agencies`);
  `list_card_purchases` the card purchases of a year (`GET /purchases?keywords=`, `GET /purchases/{id}/information`,
  `GET /purchases/{id}/payments`, and `GET /payments/{id}` for the payments of the month asked for);
  `open_card_purchase` copies last year's purchase into a new one (`POST /purchases`), unless one with the exact
  title exists; `record_card_month` writes the month on its payment (`PUT /payments/{id}`, or `POST /payments` when the
  month has none): both amounts the total including tax at a zero tax rate (or the two totals), state 2 "paid,
  complete file" when every line has a receipt, else 5 "paid, invoice to retrieve", number `NA`, the day as the
  performed date, method 3 (card), and in the comments a table of the month's card payments followed by
  `[tranibor-action:<digest>]`, then attaches ONE recap PDF (`POST /documents`, multipart, `parentType=payment`).
  A month whose payment holds that marker is `already_there`; a month a person filled in by hand (a number or a
  document, no marker) is `refused` unless the call says `replace_manual`. **None of these four writes has run
  against a real BoondManager**: their bodies are JSON:API as this server's other writes and a third-party client
  send them, replayed by the simulator only. The first real write must be made with your own token on a test
  purchase (below).
- **Any record, as a person** (since 0.11.0): generic tools search, read and, for the types you open, create, change and
  delete BoondManager's records, one by one or by lists of up to a hundred (0.12.0), each under a person's approval on a card that shows the value before and after. What is
  sensitive (timesheets, absences, pay, costs, private data, personnel actions, files, accounts) is closed to them until
  you list its family in `sensitive_data`; the README describes each. Ask whoever answers for personal data first, and
  record the decision. `serve_pay_variables` closes `list_pay_variables` the same way. A change of fifty records is about
  150 calls, and a bulk change or deletion of a hundred about 300: size `daily_call_limit` for it.
- **Opening the connector to Ask gives its members every tool of it**, each with their own BoondManager rights. Restrict
  it to the groups that need it.
- **No bank detail** is ever read or written, and nothing here pays, transfers, issues or sends an invoice: a
  draft invoice is a draft. The API user needs, and should be given, no right on bank details or payments.
- The fake is not a setting. An administrator cannot switch to it by typing a field: the platform runs it only for
  its own evaluations (the descriptor's `fake`), as a separate instance with no configuration and no network.

## At BoondManager

1. **Only if agents may decide on expenses**: the **resource id** of the person who validates expenses reports (the
   number in their resource's URL), for `validator_resource_id`. Without it everything else works, and validating,
   rejecting or reopening an expense answers `not_supported`.
2. **The least rights that serve the profiles**: read on resources, projects, orders, invoices, activity reports,
   absences and expenses reports, **for the expenses profile, read on the agency's activity and expenses settings and
   create and update on expenses reports**, **for the purchases profile, read, create and update on purchases and
   their payments and create on documents**, **and, for the HR profile, on a resource's administrative tab (its contracts) and
   its paid advantages** (a missing right on those answers `backend_error … 403`, never an empty month); create and delete on **draft invoices**; the right to validate, reject and
   reopen **expenses reports** (and be a validator allowed on them). No administration right, no access to
   banking or payment data.
3. **An API access** (Administrator, Developer space, API / Sandbox:
   https://ui.boondmanager.com/administrator/developer/apisandbox): it gives the
   `clientToken` and the `clientKey`, which an administrator copies into the matching fields of Tranibor once; the
   console never shows them again. **Each member** then copies their own `userToken` (BoondManager, user menu > My
   Boond account, API section: https://ui.boondmanager.com/boondmanager/my-account/settings) once into Tranibor, My account > Connector secrets (it is sealed and never shown again), and BoondManager decides what that member may read. Revoke
   a token at BoondManager if one leaks; an administrator can also delete a member's token in Tranibor.
4. **Optional, `verify_member_identity`**: turn it on so that a member cannot sign with a colleague's token. Every
   call then checks with BoondManager that the token belongs to the person's own account (its login or first e-mail
   must be their Tranibor address), and refuses it otherwise, before anything is read or written. It costs one call
   per token and per hour, and needs a core that sends the person's address (ADR 0339).

## Permissions

Every read of the profiles is allowed by default. Their ten writes (`create_invoice_draft`,
`discard_invoice_draft`, `validate_expense_line`, `reject_expense_line`, `reopen_expense_line`, `log_activity`,
`delete_activity`, `record_card_expenses`, `open_card_purchase`, `record_card_month`) always wait for a person: the descriptor's `human_approval` is a floor an
organisation can raise and never lower. Each write carries the platform's `action_key`, so the same governed action
replayed writes once, also after a restart (a draft invoice carries the key in its information, an action at the end of
its text, where a replay finds it). A draft created by mistake is undone by discarding it, a validation or a rejection
by reopening the line, a logged action by deleting it; an action a person wrote in BoondManager is never deleted.
`record_card_expenses` has no compensation: a line added by mistake is removed by the person in BoondManager, before
they submit the report. Neither have `open_card_purchase` (a purchase opened by mistake is deleted in BoondManager)
and `record_card_month` (a month recorded by mistake is corrected on its payment, and its marker removed from the
comments if it must be recorded again).

## In Tranibor

1. Catalogue, **Plugins**, `boondmanager`, **Configure**.
2. Fill `base_url`, `client_token` and `client_key`; `validator_resource_id` is optional. Raise or lower
   `daily_call_limit` to what your deployment can spare.
   The server refuses to start on a `base_url` that is not https, that carries a credential, on a missing field,
   or on a limit of 2,000 or more, and says which in its log; it opens no connection until its first call.
3. For the HR profile, `pay_kinds` is optional: the server classifies an advantage by the words of its type's name
   (*prime*, *bonus*, *variable* a bonus; *avance*, *acompte* a bonus advance; *indemnité*, *titre restaurant*,
   *transport*, *mutuelle* an allowance; *frais* a flat fee; anything else `other`). Read a month once, look at the
   `other` ones, and list the names the server got wrong, with the kind you want.
4. For the CRM profile, `opportunity_outcomes` is optional: without it, BoondManager's own codes 1 (won) and 2
   (lost) are the only closed stages. If your dictionary has a "postponed" or "abandoned" stage, list it here with
   the two others, for example `{"1": "won", "2": "lost", "9": "abandoned"}`.
5. `instance` and `entity` name this instance when you serve several companies: an agent reads `get_provider` to
   pick the one that serves the company it is asked about.

6. **To open writes on records**: set `confirm_argument` to `confirm`, `verify_member_identity` to true and
   `writable_record_types` to the types, in one change; the server does not start with the types alone. Leave
   `allow_delete` off until somebody needs it: most types have an archived state.

## Test it

Ask an agent that holds the connector to call `get_provider`, then `list_people` with a `name` you know: an
answer with people proves the URL and the three tokens. For the HR profile, ask `list_pay_variables`
for a month and a `person_id` you know was paid something: an answer with that person's advantages proves the API
user's right on the paid-advantages tab (the `403` message names it otherwise), and `list_movements` with the same
`person_id` proves the contracts. Then, with a person's approval,
`create_invoice_draft` on an invented small order and `discard_invoice_draft` for it: that proves the write
rights. Nothing is ever issued. For the CRM profile, `list_companies` with a `name` you know and
`list_activity_types` with `about: contact` prove the reads and your dictionary; `log_activity` on a test contact,
then `delete_activity` for it, prove the action rights. For the expenses profile, on a **test person** whose current
month has no report or a draft with lines typed by hand: `list_expense_types` with their `person_id`, then, approved,
`record_card_expenses` with one line, then the same line again under another approval. The first answers `added`, the
second `already_there`; open the report in BoondManager and check that every line typed by hand is still there with
its receipt, and how the title and the VAT read. That is the proof this server's tests cannot give. For the purchases
profile, the first write is made **with your own BoondManager token, on a test purchase** (a copy of a card's purchase,
titled so that nobody mistakes it): `get_purchase_settings`, then `list_card_purchases` for the year with
`title_prefix` set to the test title, then, approved, `record_card_month` for one month with two lines, one without a
receipt. Open the payment in BoondManager: the amounts, the state "paid, invoice to retrieve", `NA`, today's date, the
table and the marker in the comments, and ONE PDF attached that opens. Then the same month again under another
approval answers `already_there`. Then `open_card_purchase` with a test title and the test purchase as the model:
twelve payments, the same type, agency, supplier and manager. Delete both test purchases afterwards.

For the generic tools:

1. `describe_record_types`, then `search_records` on `company` with a name you know: the address and the three tokens
   are right.
2. In BoondManager, create a company nobody will mistake for a real one. Open `company` to
   writing (step 6 above).
3. Ask to change its town. The card reads `town: (empty) → …`; approve it, and look at the company in BoondManager: the
   town changed and nothing else did.
4. Do the same once for each type you open, on a test record, before any batch. Then try a batch of three. For a
   decision on reports, use a timesheet of a test employee: BoondManager tells the person.

## When it fails

- `backend_error: … (401 or 403)`: a token is wrong or revoked, or the API user lacks a right; the message names the
  call. Check the three tokens, then the user's rights (step 2).
- `backend_error: … (403) on GET /orders` (or `/invoices`, `/projects`): the person's own BoondManager profile has no right
  on that tab; another person may have it. Check it in BoondManager, signed in as them. A manager or a client shown by its
  id alone, without a name, is a record their rights hide.
- `backend_error: … (403) on GET /resources/<id>/advantages` (or `/administrative`): the API user has no right on that
  tab. The HR reads refuse to read a missing right as "nothing paid": give the right at BoondManager, then ask again.
- `rate_limited: …`: the day's ceiling is reached, or BoondManager answered 429. Nothing was sent past the limit and
  nothing is retried. Company-wide reads are the usual cause: ask for one person or one month, or
  raise the limit within what your deployment allows. The count restarts at midnight UTC.
- `not_supported: …`: the profile asked for what BoondManager has no honest equivalent of (deliveries, a decision
  on a report of several lines, a state or currency code the server does not know). Nothing was written.
- `backend_error: the expenses report … no longer holds, unchanged, the line(s) …`: BoondManager's `PUT` did not keep a
  line or a receipt the report had. Check the report in BoondManager and restore what is missing; tell the plugin's
  maintainers, since it means the PUT does not behave as its public OpenAPI reads.
- `backend_error: the payment … read after the write does not hold this action's marker`: BoondManager did not keep
  the comments the server wrote (or shortened them). Look at the payment; tell the plugin's maintainers.
- `backend_error: the payment … is recorded, but the recap PDF could not be attached`: the month is written, its
  document is not; attach it by hand. Proposing the month again answers `already_there`.
- `conflict: draft_exists …`: the order already has a draft for that period; use or discard it.
  `conflict: order_closed`, `not_a_draft`, `not_submitted`: the record is not in a state that allows the write.
- `refused: …`: the call broke a rule of the profile (a bank detail, a malformed date, a missing `action_key`).
  Nothing reached BoondManager.
- `not linked`: the person has not given their token, or gave a colleague's.
- `refused: the administrator … has not opened`: the message names the setting, `writable_record_types` or
  `sensitive_data`.
- The server does not start and says that a type `needs` a family: a type of a sensitive family is opened to writing only
  with that family.
- `the approval card has room for … lines`: the change is too long for a person to read. Ask for fewer records at a
  time; one long text is changed in several calls, a part at a time.
- `no card is made`: at least one record of the batch cannot be changed as asked. The answer names it: leave it out, or
  read it again.
- the server does not start, `needs confirm_argument`: a type is open to writing and `confirm_argument` is empty. The
  form may show a value it has not saved: choose it and save.
- `not_kept` in an answer: BoondManager accepted the call and answered another value. Look at the record.
- `held_and_not_sent` in an answer: a line held something BoondManager documents no way to send back, such as a receipt.
  Look at the record in BoondManager.
- `not_confirmed` in an answer: BoondManager accepted the call and its answer does not mention the field. Read the record.
- `conflict: … somebody changed it`: read the record again and propose the change from its current value.
- `backend_error: … it ignored the filter`: BoondManager answered records the filter excludes. Search without it.
- `… did not answer … it may have been applied`: read the record before proposing the write again.
