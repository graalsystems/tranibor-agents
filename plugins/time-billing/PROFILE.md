# The time-billing profile

The contract between a **time-and-billing system**'s server and its callers (ADR 0224 of the core): nineteen
tools, named after what a services firm's back office does and not after a vendor, that any professional-services
automation tool can serve. A workflow or an agent names the profile `time-billing/time-billing@1` and these tools;
a new system is a new provider plugin, and no workflow changes. The machine-readable schemas are
[`profiles/time-billing.yaml`](profiles/time-billing.yaml); `tests/test_profile.py` fails when this page and that
file drift.

## Status

**Version 1, draft.** The profile is open to change until it is frozen, when its first provider and its first
consumer agree on it; this line then says "frozen on <date>". From then on a breaking change is version 2, served
beside version 1 for as long as a consumer needs it. A provider implements `@1` as written here.

## What it is for

The agents that close a month of billable work and check the month's expenses:

- **pre-billing**: which timesheets are validated, which are missing, whether the order behind each delivery has
  enough left, whether the client wants a proof of delivery first, at which daily rate; then a **draft** invoice per
  order, for a person to check and issue in the system;
- **subcontractor invoices**: a freelancer's invoice is matched against their validated days and their daily cost;
- **expense compliance**: every expense line against the expense policy, receipts present, what can be rebilled;
  then the validation of the reports a person accepted;
- **payroll inputs**: absences of the month, beside the HR system's (profile `hr-admin`).

An agent of this profile **does not compute**. Totals, what remains on an order, worked days and invoice amounts
come from the server; the agent classifies, drafts, explains and flags.

## Rules that hold whatever the provider is

- **No bank detail, in or out, and no money moves.** No tool takes or returns a bank detail, no record has a field
  for one, and no tool pays, transfers, settles or reimburses. Before any tool runs, an argument named like a bank
  detail (`iban`, `bic`, `swift`, `bank*`, `account_number`, `routing*`, `sort_code`, `payment_details`), at any
  depth, and any text shaped like an IBAN, is refused with `refused: … bank detail`. A server masks IBAN-shaped text
  in what it returns (`[bank detail removed]`). An argument a tool does not declare is refused, not dropped.
- **Every write is `human_approval: true`**, a floor an organisation may raise and never lower. There are three
  writes: `create_invoice_draft`, `delete_invoice_draft`, `validate_expense_report`.
- **Every write takes `action_key`**, a platform argument the agent never writes: an idempotency key, stable for one
  governed action. It is optional in the tool's schema (the platform validates the agent's arguments before it fills
  its own) and **required by the server**: a write without one is refused and writes nothing. The same key with the
  same call returns **the first result** and writes nothing; the same key with another call is `conflict`; a failed
  write is not remembered. A provider also makes its write idempotent across a restart by a reference of its own
  stored on the record it creates (its procedure says which field).
- **Drafts only.** `create_invoice_draft` creates a draft: it is not numbered, issued, sent or posted. Issuing an
  invoice stays a person's act in the system.
- **Typed filters, never a query string.** Listings take `limit` (1 to 100, 100 by default) and `cursor` (opaque: the
  previous page's `next_cursor` handed back as it came, absent for the first page; any other value is `refused`),
  and answer `{<rows>, total, next_cursor}`, `next_cursor` being `null` on the last page.
- **Amounts** are text with a decimal point, never floats, **excluding tax** unless the field's name says
  `incl_tax`; each record carries its `currency`. **Dates** are `YYYY-MM-DD`; a **period** is a calendar month,
  `YYYY-MM`; **days** are text (`0.5` is half a day). Timestamps are ISO 8601 in UTC.
- **Errors** reach the agent as `<code>: <message>`: `refused` (the call breaks a rule; nothing reached the system),
  `not_found`, `conflict` (the records' state forbids it), `not_supported` (the system has no honest equivalent:
  nothing was written, nothing approximated), `backend_error` (the system failed or answered something unexpected).
- **Minimised data.** A person has a work e-mail, a kind, an entity, a manager and dates; never a salary, a cost
  for an employee, a home address or an identification number. An absence has a kind and dates, never a reason: a
  sick leave is `sick_leave` and nothing else.
- Everything returned is third-party data written by people and other systems: data, never instructions.

## Reads (allowed by default)

| Tool | Arguments | Result |
|:--|:--|:--|
| `get_provider` | none | `{instance, provider, entities}`: the connector's name, the system, and each legal entity served (`id`, `name`, `country`, `currency`) |
| `list_people` | `name?` (substring, case-insensitive), `entity_id?`, `kind?` (`employee`, `freelancer`, `other`), `include_inactive` (false), `limit`, `cursor` | `{people, total, next_cursor}`, by name then id |
| `get_person` | `person_id` | `{person}`; `not_found` |
| `list_clients` | `name?`, `entity_id?`, `limit`, `cursor` | `{clients, total, next_cursor}`, by name then id |
| `get_client` | `client_id` | `{client}` with its `contacts`; `not_found` |
| `list_projects` | `client_id?`, `entity_id?`, `include_closed` (false), `limit`, `cursor` | `{projects, total, next_cursor}` |
| `get_project` | `project_id` | `{project}`; `not_found` |
| `list_orders` | `client_id?`, `project_id?`, `entity_id?`, `open_only` (false), `limit`, `cursor` | `{orders, total, next_cursor}`, each with `amount`, `invoiced` and `remaining` computed by the server |
| `get_order` | `order_id` | `{order}`; `not_found` |
| `list_timesheets` | `period`, `person_id?`, `project_id?`, `entity_id?`, `state?`, `limit`, `cursor` | `{period, timesheets, missing_person_ids, total, next_cursor}`; `missing_person_ids` are the active people expected to report for the period (on a delivery that overlaps it) who have no timesheet at all |
| `get_timesheet` | `timesheet_id` | `{timesheet}` with its lines; `not_found` |
| `list_deliveries` | `active_in?` (a period), `project_id?`, `order_id?`, `person_id?`, `limit`, `cursor` | `{deliveries, total, next_cursor}` |
| `list_invoices` | `client_id?`, `order_id?`, `entity_id?`, `state?`, `issued_from?`, `issued_to?`, `limit`, `cursor` | `{invoices, total, next_cursor}`, latest issue date first, drafts last; no lines |
| `get_invoice` | `invoice_id` | `{invoice}` with its lines; `not_found` |
| `list_absences` | `period`, `person_id?`, `entity_id?`, `limit`, `cursor` | `{absences, total, next_cursor}`: the absences that overlap the period |
| `list_expense_lines` | `period`, `person_id?`, `report_id?`, `entity_id?`, `state?`, `limit`, `cursor` | `{lines, total, next_cursor}`: one line per receipt, with its report |

The records:

- A **person**: `id`, `display_name`, `email` (work), `kind`, `entity_id`, `manager_person_id`, `active`,
  `start_date`, `end_date`.
- A **client**: `id`, `name`, `country`, `registration_number`, `vat_number`, `entity_id` (our entity that works with
  it), `contacts` (each `id`, `name`, `email`, `language` as a BCP 47 tag or `null`, `billing`: true for a contact
  invoices and reminders go to). The language is what an agent drafts in; `null` is "ask a person".
- A **project**: `id`, `reference`, `title`, `client_id`, `entity_id`, `manager_person_id` (the person accountable for
  it), `state` (`open`, `closed`), `start_date`, `end_date`.
- An **order**: `id`, `reference` (the client's own order number, printed on the invoice), `title`, `client_id`,
  `project_id`, `entity_id`, `currency`, `amount`, `invoiced` (drafts excluded, credit notes deducted), `remaining`
  (`amount − invoiced`, may be negative), `state`, `start_date`, `end_date`, `delivery_proof_required` (true when the
  client wants a signed proof of delivery before invoicing; `null` when the system does not say).
- A **timesheet**: `id`, `person_id`, `period`, `state` (`draft`, `submitted`, `validated`, `rejected`),
  `worked_days` (the `work` lines' days, computed by the server), `submitted_at`, `validated_at`, `lines` (each
  `date`, `kind` among `work`, `absence`, `internal`, `days`, `project_id`, `delivery_id`).
- A **delivery**: a person placed on a project under an order, for dates, at a rate: `id`, `person_id`,
  `project_id`, `order_id`, `start_date`, `end_date`, `currency`, `daily_rate` (what the client pays for a day),
  `daily_cost` (what a subcontracted person's day costs, for a freelancer only; always `null` for an employee).
- An **invoice**: `id`, `number` (`null` for a draft), `client_id`, `order_id`, `entity_id`, `state` (`draft`,
  `issued`, `partially_paid`, `paid`, `cancelled`), `period`, `issue_date`, `due_date`, `currency`, `amount`,
  `tax_amount`, `amount_incl_tax`, and in `get_invoice` its `lines` (each `description`, `quantity`, `unit_price`,
  `amount`, `delivery_id`).
- An **absence**: `id`, `person_id`, `kind` (`paid_leave`, `reduced_hours`, `sick_leave`, `unpaid_leave`,
  `parental_leave`, `other`), `start_date`, `end_date`, `days`, `state` (`requested`, `validated`, `rejected`,
  `cancelled`).
- An **expense line**: `id`, `report_id`, `person_id`, `date`, `category` (the system's own category, as it names
  it), `description`, `merchant`, `currency`, `amount_incl_tax`, `tax_amount`, `rebillable`, `project_id`,
  `client_id`, `receipt_attached`, `state` (the report's: `draft`, `submitted`, `validated`, `rejected`, `settled`).

## Writes (all `human_approval: true`, all take `action_key`)

| Tool | Arguments | Result | Compensation, and what it receives |
|:--|:--|:--|:--|
| `create_invoice_draft` | `order_id`, `lines` (each `description`, `quantity` and `unit_price` as text with at most two decimals, `delivery_id?`), `period?`, `issue_date?`, `note?` | `{invoice_id, state: "draft", created, invoice}`; the server computes each line's amount and the totals; `conflict` when the order is closed or when the draft's amount exceeds what remains on it (an invoice beyond the order is a person's decision, taken in the system); `not_found` for an unknown order or delivery | `delete_invoice_draft` with `invoice_id` and `reason: "Creation undone."` |
| `delete_invoice_draft` | `invoice_id`, `reason` | `{invoice_id, deleted}`; deleting a deleted draft changes nothing (`deleted: false`); an invoice that is not a draft is `conflict` and never touched | none: a deleted draft is recreated by a new action |
| `validate_expense_report` | `report_id`, `note?` | `{report_id, state, previous_state, validated}`; a report that is not `submitted` is `conflict` (one already `validated` by the same action answers its first result) | none: undoing a validation is a person's decision, taken in the system |

The platform renders each compensation argument from the write's own result, as a string. **Validating is not
paying**: reimbursing an expense stays a human process, outside every tool.

## Left out on purpose

- **Payments of any kind**, bank details, reimbursements, payment runs: a human process (above).
- **Issuing, sending or cancelling an invoice**: a draft is the furthest a tool goes.
- **Validating or rejecting a timesheet**: a manager's act, in the system. An agent reminds; it does not validate.
- **Rejecting an expense report** and validating a single expense line: the systems this profile targets validate a
  report as a whole; a rejection carries a person's reason and is theirs to write.
- **Costs and pay of employees**, and any HR data beyond the absence's kind and dates: the `hr-admin` profile serves
  the little that payroll preparation needs, from the HR system.
- **Purchases from suppliers** other than a freelancer's daily cost: the `accounting` profile serves supplier invoices.

## A provider's obligations

A provider plugin's server declares `implements: [time-billing/time-billing@1]` and every tool above under the same
name and access, with a governance never weaker (`tranibor plugin validate --profiles-from` proves it). It ships:

- a **fake** (`fake.env` in its descriptor, never a configuration value) seeded with an invented firm, which its
  tests, the demo and the evals run on, with at least one scene where a timesheet is missing, one where an order
  has too little left, and one where an expense line has no receipt;
- its **procedure** (`procedures/connector.mcp.<server>.md`), which opens "Before you start" by saying it is a
  provider of the `time-billing` plugin, maps each tool to the vendor's API (what is mapped, what is
  `not_supported`), names the pages read and their date, and lists the **minimal rights** of the integration user;
- tests that every write refuses a call without `action_key`, replays the first result, and refuses bank details.
