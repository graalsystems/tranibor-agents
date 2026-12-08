# The BoondManager server: what it serves, and what it assumes

The server implements the profile `time-billing/time-billing@1` (`plugins/time-billing/profiles/PROFILE.md`) as is:
nineteen operations, the same names, arguments, errors and idempotence. This page holds only what that profile
cannot say about BoondManager: the two engines, the call ceiling, and every place the mapping is an assumption.
**Where this page and the code differ, the code wins and this page is a bug.**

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
  `clientKey`, built per request. Tokens never appear in a log or an error.
- **No redirect is followed, nothing is retried, and the server reaches only the host of `base_url`.**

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

`BOOND_READ_ENGINE=postgres` serves the fourteen reads from a **mirror** of BoondManager instead of its REST API.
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
| `boond_resources` | `id`, `first_name`, `last_name`, `email1`, `title`, `type_of`, `state` |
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
| `list_absences` | `boond_absences` |
| `list_expense_lines` | `boond_expenses` |
| `list_deliveries` | none: `not_supported` (BoondManager's deliveries are missions, not delivery notes or acceptance reports) |

What the mirror does not serve, and the answer: an invoice's `lines` (a list, so a child table) are left out of
`get_invoice`; an order's `rates` are left out of `get_order`; days on an order (`ordered_days`) are not served.
A missing table is `backend_error` naming it; a mirror that cannot be reached is `backend_error: the mirror could
not be reached` (the connection string is never written in a message or a log).

**Freshness.** The mirror lags the pipeline that fills it, by its schedule (hours, typically): an answer is as old
as the last load. Decisions that must see the current state read it from BoondManager: every write checks the
record through the REST API before it writes, and answers `conflict` on what it finds there, not on the mirror.
