# The BoondManager server: what it serves, and what it assumes

The server implements two profiles as they are: `time-billing/time-billing@1` (`plugins/time-billing/profiles/PROFILE.md`,
nineteen operations: the same names, arguments, errors and idempotence) and, since 0.2.0, `hr-admin/hr-admin@1`
(`plugins/hr-admin/profiles/PROFILE.md`, five read operations), which share `get_provider` and `list_absences`:
twenty-two tools. This page holds only what those profiles cannot say about BoondManager: the two engines, the call
ceiling, and every place the mapping is an assumption. **Where this page and the code differ, the code wins and this
page is a bug.**

## Engines and calls

| | `api` engine | `postgres` engine |
|:--|:--|:--|
| Reads | BoondManager REST, `GET`, one call per page (and a few detail calls) | `SELECT` on the mirror, no call to BoondManager |
| Fresh | always | as of the pipeline's last load |
| Counts against the ceiling | every request | nothing (only the writes) |
| Writes | REST | REST (always) |

- **The counter.** Every HTTP request to BoondManager is reserved against `daily_call_limit` (UTC day) before it
  is sent; past it the call answers `rate_limited` and nothing is sent. A 429 from BoondManager is `rate_limited`
  too, never retried. The form refuses a limit of 2,000 or more. The count is in the process: a restart restarts
  the day (the pod has no volume), so the default is 1000, half the budget. `GET /healthz` reports the day's
  count and limit.
- **A listing costs calls.** One page of up to 100 rows is one call; `list_expense_lines` adds one call per
  distinct report on the page to know whether a receipt is attached; a decision on an expense line walks
  `/expenses` to count the report's lines. Prefer the `postgres` engine for heavy reading.
- **Authentication.** `X-Jwt-Client-Boondmanager`: an HS256 JWT over `{userToken, clientToken}` signed with the
  `clientKey`, built per request. The `clientToken` and `clientKey` are the organisation's; the `userToken` is the
  calling member's own, read per call from `X-Tranibor-Member-Secret-User-Token` (core ADR 0278), never configured.
  Without it a call that reaches BoondManager is `not linked` (nothing is sent or counted); there is no
  organisation-level user token and no fallback, because the platform sends nothing both for a call with no person
  and for a person who has set nothing. Tokens never appear in a log or an error.
- **No redirect is followed, nothing is retried, and the server reaches only the host of `base_url`.**

## The HR profile (`hr-admin/hr-admin@1`)

Why: for a company whose absences and pay variables live in BoondManager, and whose Lucca account has no Absences
module and gets 403 on its variable items (Lucca then serves the directory only). Read only, no write, no `human_approval`. **Everything below was
measured by a nightly extraction of a production tenant (its resource, advantage, contract and absence reads), and the server was proved only on the simulator and a stubbed API: nothing here has run against a real
BoondManager.**

| Tool | From BoondManager | What it answers instead of a guess |
|:--|:--|:--|
| `list_pay_variables` | `GET /resources/{id}/advantages` (the tab "Avantages versés": one row per payment, dated, with its type, quantity and `costPaid`), one call per person | `state`: see below. Nothing is ever a salary |
| `list_absences` | `GET /absences` (the same read as time-billing's), plus the resource list for the work e-mail | `kind: parental` is `not_supported`; a sick leave carries dates and days only |
| `list_movements` | `GET /resources/{id}/administrative`, the contracts in `included`: their start and end dates | no `contract_type`, no `departure_category`: not served |
| `list_leave_balances` | nothing | always `not_supported` |
| `get_provider` | the settings | the same tool as time-billing's |

- **A pay variable is a paid advantage.** `kind` comes from the advantage type's NAME (its `reference` is an agency's
  own configuration number, the same integer means two things on two contracts: measured), by words: *prime*, *bonus*,
  *variable*, *13e*, *commission* a `bonus`; *avance*, *acompte*, *advance* a `bonus_advance`; *frais* a `flat_fee`;
  *indemnité*, *titre restaurant*, *repas*, *abonnement*, *transport*, *mutuelle*, *forfait*... an `allowance`;
  anything else `other`. This is a heuristic on a tenant's own labels: the administrator's `pay_kinds` map (type name to
  kind, any case) wins, and is the way to correct it. `amount` is `costPaid` as written (two decimals, more only when
  the value has them), `currency` is the code mapped as everywhere (0 is EUR, another code is `not_supported` and
  fails the listing rather than being guessed), `quantity` is the advantage's quantity with `unit: units`, `label` is
  the type's name with any IBAN-shaped text replaced by `[redacted]`. `id` is `<person id>:<advantage id>`, and the
  period is the month of the advantage's date: an advantage with no date belongs to no period and is not listed.
- **`state` is `draft`, always, and a `state` filter is `not_supported`.** BoondManager has no state on a paid
  advantage (hr-admin finding tranibor-agents#109 says the same of Lucca), and the profile still requires one. `draft`
  is the profile's most cautious value; here it only means "BoondManager does not say", not "not final in
  BoondManager". An agent must not treat it as a fact about payroll.
- **No salary, ever.** The contract in `included` carries `monthlySalary`, a daily cost, a charge factor and a
  classification in production. `hr.contract_span` keeps the two dates and drops the rest on the spot; the closed
  output shapes cannot carry anything else; `clean_output` is the last lock: a field named like a salary, a gross or net
  amount or a contract's pay makes the answer a `backend_error` (a defect is loud, never dropped), a bank-named key is
  dropped and an IBAN-shaped text is redacted. No bank detail is read, and one in an argument is refused before any tool
  runs, as for the other tools.
- **Movements are employments, not contracts.** A contract that starts the day after the previous one ends (or inside
  it) continues it: one `arrival` on the first day of an employment, one `departure` on the last day when it has one
  (`endDate` taken as the effective date; an empty one is a running contract). A contract with no start date dates no
  movement. A person who leaves and comes back has two arrivals and one departure. A resource with no contract (a
  freelancer, typically) has no movement.
- **Absences overlap the range.** `from` and `to` keep the absences that overlap the range, as the HR profile says
  (time-billing said "by start date"; the two profiles define the same tool differently, and a server can serve only
  one reading, so it follows the explicit one; a caller of time-billing's `list_absences` therefore also gets an
  absence that began before `from`). `email` is exact and case-insensitive.
- **`parental` is never answered.** time-billing's closed `kind` has no `parental`, and the server's answer must fit
  both profiles, so a parental or maternity absence is served as `other` and asking for `kind: parental` is
  `not_supported`. Absence types are a tenant's own names, mapped by words as for time-billing.
- **Leave counters are not served.** that extraction proves no BoondManager route for a counter (accrued, taken,
  remaining); the absences are the only leave data it extracts. `list_leave_balances` checks its arguments, then
  answers `not_supported`, naming the leaves as what is served; it reads nothing.
- **What it costs.** There is no bulk route (`GET /advantages` is a 403 from the WAF, `GET /contracts` a 405), so
  `list_pay_variables` and `list_movements` each cost one call per person (the whole company without `person_id`: about
  365 calls in the measured tenant, plus one per extra page of a person's advantages), and `list_absences` adds the
  resource list (one call per 500). A scan is held 60 seconds, so the pages of one
  listing and the same people read again do not spend it twice; past that it is read again. Give `person_id` whenever
  the question is about one person. Both reads **always use the REST API**, also with the `postgres` engine: the
  documented mirror has no advantages and no contracts table, so they count against `daily_call_limit`. Only
  `list_absences` reads the mirror on that engine (its `boond_resources.email1` gives the e-mail).
- **A 403 is an error, not an empty month.** That extraction skips a person whose advantages answer 403 or
  404, to keep a nightly run alive. A payroll read cannot: a missing right read as "nothing was paid" is a falsehood. A
  404 on one person's advantages (no tab) skips that person; a 403 is `backend_error` naming the call and the API user's
  rights.

## Writes

| Operation | BoondManager call | Notes |
|:--|:--|:--|
| `create_invoice_draft` | `POST /invoices?method=legacy`, then `PUT /invoices/{id}/information` | the information carries `tranibor-<hash of action_key>`, which lets a replay after a restart find the draft; if that second call fails the draft is deleted, so no orphan blocks the one-draft-per-period rule |
| `discard_invoice_draft` | `DELETE /invoices/{id}` | only a draft; the answer says `state: cancelled`, BoondManager keeps no such state |
| `validate_expense_line` | `POST /expenses-reports/{id}/validate` | `expectedValidator` is `validator_resource_id`; BoondManager's validate takes no comment, so `comment` is not sent |
| `reject_expense_line` | `POST /expenses-reports/{id}/reject` | `reason` is the comment; `rejectTypeOf` is `correctionForPreviousValidator` |
| `reopen_expense_line` | `POST /expenses-reports/{id}/unvalidate` | only a validated report; a rejected or draft one is `not_supported` |

A draft invoice is created with no tax rate ids (`taxRates: []`): a tenant that requires one needs the mapping
extended. The server never issues, numbers, sends or pays an invoice.

## What BoondManager cannot serve

- **Deliveries.** `GET /deliveries` does not exist (405) and what BoondManager calls a delivery is a mission.
  `list_deliveries` answers `not_supported` on both engines.
- **Expense decisions are per report.** BoondManager validates a whole expenses report; the profile decides on a
  line. A report with one line is served; with several, the decision is `not_supported` and nothing is written. A
  line's id is `<report id>:<line number>`.
- **Orders.** `remaining_days`, `ordered_days` and `rates` are not served (BoondManager's order has amounts, not
  a day rate); `remaining_amount` is computed by the server as ordered minus invoiced.
- **Invoices.** A credit note's amounts are negative. `cancelled` is never returned (BoondManager deletes a draft).
  The mirror returns no `lines`.
- **Projects.** `list_projects` with `person_id` is `not_supported` on the `api` engine.

## Assumptions (to check on your tenant)

Dictionaries are per tenant. These codes are taken from BoondManager's usual configuration and from the
simulator, and are not proved against a real tenant: resource type 0 employee and 1 freelance; order states 0
draft, 1 active, 2 closed, 3 cancelled; invoice states 0 draft, 1 issued, 2 paid; currency 0 is EUR (any other code
is `not_supported`); people are inactive when their state is in `inactive_resource_states`. A project is `closed`
once its end date is past. An invoice's `period` is its start month. Timesheet states map `savedAndNoValidation`
to `draft`, `waitingForValidation` to `submitted`, `validated`, `rejected`. Nothing here was run against a real
BoondManager: the proof is the contract tests against the simulator (`boondmanager-mock`) and the mirror tests.

## The postgres engine

`BOOND_READ_ENGINE=postgres` serves the fourteen time-billing reads (not the HR ones that have no table: see above) from a **mirror** of BoondManager instead of its REST API.
It sends no call to BoondManager (nothing is counted against `BOOND_DAILY_CALL_LIMIT`); the five writes still go
through the REST API. The engine only reads: its connections are read-only (`default_transaction_read_only=on`,
`statement_timeout` 15 s), it runs `SELECT` only, and every value is a bound parameter.

**The mirror.** A PostgreSQL schema (`BOOND_POSTGRES_SCHEMA`, default `raw`) in which each BoondManager
collection is one table, loaded by a pipeline that reads the REST API (for example a dlt pipeline) in this row form:
`id` and `type`; every attribute a snake_case column (`startDate` is `start_date`, `email1` stays `email1`); each
relationship `<rel>` two columns `<rel>_id` and `<rel>_type`; a nested object flattened with `__`
(`expensesReport.resource.id` is `expenses_report__resource__id`); a list is not a column. A table may hold more
columns than listed (the engine reads every column and uses only these; a `bank_detail_*` column, if the mirror has
one, is never read into an answer). `engines/postgres_schema.py` holds the reference DDL.

| Table | Columns the engine reads |
|:--|:--|
| `boond_resources` | `id`, `first_name`, `last_name`, `email1`, `title`, `type_of`, `state` (also read by `list_absences` for the e-mail) |
| `boond_companies` | `id`, `name` |
| `boond_projects` | `id`, `reference`, `title`, `start_date`, `end_date`, `currency`, `company_id`, `main_manager_id` |
| `boond_orders` | `id`, `number`, `reference`, `state`, `date`, `project_id`, `turnover_ordered_excluding_tax`, `turnover_invoiced_excluding_tax` |
| `boond_invoices` | `id`, `reference`, `state`, `date`, `start_date`, `end_date`, `expected_payment_date`, `currency`, `is_credit_note`, `turnover_invoiced_excluding_tax`, `turnover_invoiced_including_tax`, `order_id` |
| `boond_times` | `id`, `start_date`, `duration`, `times_report_id`, `project_id`, `work_unit_type__activity_type` |
| `boond_times_reports` | `id`, `term`, `state`, `resource_id` |
| `boond_absences` | `id`, `start_date`, `end_date`, `duration`, `title`, `work_unit_type__name`, `absences_report__state`, `absences_report__resource__id`, `absences_report__resource__first_name`, `absences_report__resource__last_name` |
| `boond_expenses` | `id`, `start_date`, `reinvoiced`, `amount_including_tax`, `tax`, `title`, `currency`, `expense_type__name`, `expenses_report__id`, `expenses_report__state`, `expenses_report__resource__id`, `expenses_report__resource__first_name`, `expenses_report__resource__last_name`, `project__id`, `has_attachment` |

`has_attachment` of `boond_expenses` is **not** a BoondManager attribute: the loading pipeline must add it
(true when a receipt is attached to the line's expenses report). Without that column, `list_expense_lines` answers
`not_supported`, because `has_receipt` is required and a guess would be a falsehood.

| Tool | Tables |
|:--|:--|
| `list_people`, `get_person` | `boond_resources` |
| `list_projects`, `get_project` | `boond_projects`, `boond_companies` (client name), `boond_resources` (manager); `person_id` also `boond_times_reports`, `boond_times` |
| `list_orders`, `get_order` | `boond_orders`, `boond_projects`, `boond_companies` |
| `list_timesheets`, `get_timesheet` | `boond_times_reports`, `boond_times` (days and lines), `boond_resources` |
| `list_invoices`, `get_invoice` | `boond_invoices`, `boond_orders`, `boond_projects`, `boond_companies` |
| `list_absences` | `boond_absences`, `boond_resources` (`email1`, the work e-mail) |
| `list_pay_variables`, `list_movements` | none: always the REST API (no advantages or contracts table in the mirror) |
| `list_expense_lines` | `boond_expenses` |
| `list_deliveries` | none: `not_supported` (BoondManager's deliveries are missions, not delivery notes or acceptance reports) |

What the mirror does not serve, and the answer: an invoice's `lines` (a list, so a child table) are left out of
`get_invoice`; an order's `rates` are left out of `get_order`; days on an order (`ordered_days`) are not served.
A missing table is `backend_error` naming it; a mirror that cannot be reached is `backend_error: the mirror could
not be reached` (the connection string is never written in a message or a log).

**Freshness.** The mirror lags the pipeline that fills it, by its schedule (hours, typically): an answer is as old
as the last load. Decisions that must see the current state read it from BoondManager: every write checks the
record through the REST API before it writes, and answers `conflict` on what it finds there, not on the mirror.
