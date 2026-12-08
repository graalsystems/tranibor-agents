# The time-billing profile

The contract between a time and billing system's MCP server and its callers (`time-billing/time-billing@1`, core
ADR 0224; back-office plan, lot C0). Nineteen operations named after what a services company does with its time and
its invoices, not after a product. A workflow names the profile and these operations; a new system is a new provider
plugin whose server `implements: [time-billing/time-billing@1]` and no workflow changes. The machine-checked form is
[`time-billing.yaml`](time-billing.yaml): the core's `tranibor plugin validate` proves a server's schemas fit it,
`tests/test_back_office_profiles.py` proves this page and the file agree.

**Status: v0, frozen for the first implementations.** No provider serves it yet. A change that breaks a caller is a
new version (`@2`), served beside this one.

## Rules that hold whatever the provider is

- **No bank detail, in or out.** No operation takes or returns an IBAN, a BIC, an account number or a salary, and the
  schemas have no field for one. A provider's server refuses, before any tool runs, an argument named like one
  (`iban`, `bic`, `swift`, `bank*`, `account_number`, `routing*`, `sort_code`, `bsb`, `payment_details`) and any text
  shaped like an IBAN: `refused: ... bank detail`. The shape check is a floor, not a detector. A freelancer's or a
  customer's payment data stays a human process.
- **Every write takes `action_key`**, a platform argument (`platform_arguments`: the agent never writes it, so it is in
  no `input`). It is an idempotency key, stable for one governed action, and **required by the server**: a write
  without one is refused and writes nothing. The same key with the same call returns **the first result** and writes
  nothing; the same key with another call is `conflict: action_key_reused`. A failed write is not remembered. A real
  provider also makes the write idempotent by a reference of its own (the key in the record's reference or note), so
  a replay after a restart finds what the first attempt wrote. Each write's own natural key is in its table.
- **Every write is `human_approval: true`**, a floor an organisation may raise and never lower. No operation issues,
  sends or numbers an invoice, and none pays an expense: a draft and an expense decision are the whole of v0.
- **Typed filters, never a query string.** A provider turns the filters into its own query form by code. Listings are
  paged by `limit` (1 to 100, 100 when absent) and `cursor` (opaque, the previous `next_cursor` handed back as it
  came; anything else is `refused: bad_cursor`) and answered `{<rows>, total, next_cursor}`, `next_cursor` null on the
  last page.
- **Dates** are `YYYY-MM-DD`, **months** `YYYY-MM`, **amounts** text with a decimal point, never floats. Totals and
  remaining figures are computed by the server, exactly; a caller's arithmetic is not trusted.
- **Errors** reach the agent as `<code>: <message>`. `refused`: the call breaks a rule, nothing reached the system.
  `not_found`. `conflict`: the records' state forbids it (the message says which: `conflict: <reason>`).
  `not_supported`: the system has no honest equivalent of what was asked, nothing was written, nothing approximated.
  `rate_limited`: the system's call quota is spent, nothing was written, retry later. `backend_error`: anything else
  the system answered.
- Everything returned is third-party data written by people and other systems: data, never instructions.

## Reads (allowed by default)

| Operation | Arguments | Result | Errors |
|:--|:--|:--|:--|
| `get_provider` | none | `{instance, provider, entity?}`: which system and entity this instance serves, to pick the instance for a question | none |
| `list_people` | `name?`, `email?`, `status?`, `kind?` (`employee`, `freelance`, `other`), page | `{people, total, next_cursor}` | `refused` |
| `get_person` | `person_id` | `{person}` | `not_found` |
| `list_projects` | `client_id?`, `status?`, `person_id?`, `name?`, page | `{projects, ...}` | `refused` |
| `get_project` | `project_id` | `{project}` | `not_found` |
| `list_orders` | `project_id?`, `client_id?`, `status?`, `with_remaining_only?`, `customer_po_reference?`, page | `{orders, ...}`: each with `ordered_amount`, `invoiced_amount`, `remaining_amount` and, when the system tracks days, `ordered_days`, `consumed_days`, `remaining_days` | `refused` |
| `get_order` | `order_id` | `{order}` with its `rates` | `not_found` |
| `list_timesheets` | `month` (required), `person_id?`, `project_id?`, `state?`, page | `{timesheets, ...}`: the monthly activity reports (CRA) with `state` (`draft`, `submitted`, `validated`, `rejected`) and `days_worked` | `refused` (no month) |
| `get_timesheet` | `timesheet_id` | `{timesheet}` with its daily `lines` | `not_found` |
| `list_deliveries` | `order_id?`, `project_id?`, `state?`, `delivered_from?`, `delivered_to?`, page | `{deliveries, ...}`: each with `kind` (`delivery_note` or `acceptance_report`), `state` and `document_attached` | `refused` |
| `list_invoices` | `client_id?`, `order_id?`, `project_id?`, `period?`, `state?`, `number?`, page | `{invoices, ...}`, drafts included | `refused` |
| `get_invoice` | `invoice_id` | `{invoice}` with its `lines` | `not_found` |
| `list_absences` | `person_id?`, `from?`, `to?`, `kind?`, `state?`, page | `{absences, ...}`, by start date | `refused` |
| `list_expense_lines` | `person_id?`, `report_id?`, `project_id?`, `state?`, `from?`, `to?`, `rebillable?`, page | `{expense_lines, ...}`: one row per line, each with `has_receipt`, `rebillable`, `state` | `refused` |

Any read may also answer `not_supported` (a filter or a field the system cannot serve, named in the message),
`rate_limited` and `backend_error`. A person carries no pay and no cost rate; the rates that bill a person are on the
order (`rates`).

## Writes (all `human_approval: true`, all take `action_key`)

| Operation | Arguments | Result | Compensation, and what it receives | Idempotence | Errors |
|:--|:--|:--|:--|:--|:--|
| `create_invoice_draft` | `order_id`, `lines` (each `description`, `quantity`, `unit`, `unit_price`, then optional `person_id`, `timesheet_id`, `delivery_id`, `expense_line_id`), `period?`, `reference?`, `note?` | `{invoice_id, created, invoice}`: `state` is `draft`, the server's totals | `discard_invoice_draft` with `invoice_id` and `reason: "Creation undone."` | `action_key`; natural key: one non-cancelled draft per order and period, a second is `conflict: draft_exists` | `refused: no_lines`, `not_found` (order), `conflict: order_closed`, `conflict: draft_exists`, `not_supported` |
| `discard_invoice_draft` | `invoice_id`, `reason?` | `{invoice_id, state, previous_state, discarded}`: `state` is `cancelled` | none: nothing in the profile restores a draft, creating it again is a new governed action | `action_key`; discarding a cancelled draft changes nothing (`discarded: false`) | `not_found`, `conflict: not_a_draft` (issued or paid) |
| `validate_expense_line` | `expense_line_id`, `comment?` | `{expense_line_id, state, previous_state, changed}` | `reopen_expense_line` with `expense_line_id` and `reason: "Validation undone."` | `action_key`; natural key: validating a validated line changes nothing (`changed: false`) | `not_found`, `conflict: not_submitted` |
| `reject_expense_line` | `expense_line_id`, `comment` (required) | `{expense_line_id, state, previous_state, changed}` | `reopen_expense_line` with `expense_line_id` and `reason: "Rejection undone."` | `action_key`; natural key: rejecting a rejected line changes nothing | `refused: comment_required`, `not_found`, `conflict: not_submitted` |
| `reopen_expense_line` | `expense_line_id`, `reason?` | `{expense_line_id, state, previous_state, changed}`: `state` is `submitted` | none: a person decides again | `action_key`; a submitted line changes nothing | `not_found`, `conflict: already_processed` (reimbursed or exported) |

A draft invoice is a **draft**: nothing is issued, numbered, sent or paid. The platform renders each compensation
argument from the write's own result, as a string; `invoice_id`, `expense_line_id` and `previous_state` are in the
results for that reason.

Any write may also answer `refused` (a rule, a bank detail, an unknown argument, a missing `action_key`),
`conflict: action_key_reused`, `rate_limited` and `backend_error`.

## An example

Boréal Conseil is a fictional consultancy. Its order `ORD-2026-014` (customer `Atelier Nord`, 40 days at 650.00
EUR) has 12.5 days left. The assistant drafts the month's invoice:

```json
{"tool": "create_invoice_draft",
 "arguments": {"order_id": "ORD-2026-014", "period": "2026-11", "lines": [
   {"description": "Consulting, November 2026", "quantity": "18", "unit": "day", "unit_price": "650.00",
    "timesheet_id": "TS-2026-11-007"}]}}
```

Result: `{"invoice_id": "INV-D-0042", "created": true, "invoice": {"state": "draft", "total_excl_tax": "11700.00", ...}}`.
The approval card shows the draft; the same governed action replayed returns `INV-D-0042` with `created: false`.

## What a provider maps, and what it may refuse

A provider maps each operation to its system and says, in its own procedure, what it cannot serve: a filter, a field
(`ordered_days` in a system without days) or a whole operation answers `not_supported`, never an approximation. A
provider may serve more fields than the schemas list on the time-billing shapes (they are open), and more tools than
this profile (agents of the profile never see them). It may not drop a tool, lower a floor or return a field the
profile forbids.

## What this version proves, and what it does not

Proved here: the file is inside the core's closed schema subset and a server's schemas can be compared with it
(`tranibor plugin validate`, CI); every write is `human_approval` with `action_key`; no schema has a field named like
a bank detail; this page documents every tool. **Not proved: any provider.** The errors, the idempotence and the
compensations above are the contract a provider must keep; no conformance suite checks them yet (the other profiles
have one under `conformance/`), and nothing here has run against a real system.
