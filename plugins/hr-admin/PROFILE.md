# The hr-admin profile

The contract between an **HR administration system**'s server (an HRIS) and its callers (ADR 0224 of the core): six
tools, all reads, serving the least that payroll preparation and arrival and departure checklists need. A workflow or
an agent names the profile `hr-admin/hr-admin@1` and these tools; a new HR system is a new provider plugin, and no
workflow changes. The machine-readable schemas are [`profiles/hr-admin.yaml`](profiles/hr-admin.yaml);
`tests/test_profile.py` fails when this page and that file drift.

## Status

**Version 1, draft.** The profile is open to change until it is frozen, when its first provider and its first
consumer agree on it; this line then says "frozen on <date>". From then on a breaking change is version 2, served
beside version 1 for as long as a consumer needs it.

## What it is for

- **payroll inputs**: the month's leaves and their kinds, the leave balances, who arrives and who leaves, so that an
  agent assembles the inputs a payroll provider asks for (with the absences and expenses of the profile
  `time-billing`) and checks the payslips against them; the counts of days come from the server;
- **arrivals and departures**: who, when, which entity, which team, which role and which manager, so that an agent
  prepares the checklist (accounts, equipment, access) for a person to run.

## Rules that hold whatever the provider is

- **Version 1 writes nothing.** Every tool is `access: read`.
- **Minimised by the contract, not by the agent.** No tool takes or returns a salary or any element of pay, a bank
  detail, a national identification or social security number, a birth date, a home address, a personal phone or
  e-mail, a nationality, or a reason for a leave. A sick leave is the kind `sick_leave` and its dates, nothing more.
  A provider whose API returns more drops it in the server, before it answers, and its tests prove it. An argument
  named like a bank detail or any text shaped like an IBAN is refused with `refused: … bank detail`. An argument a
  tool does not declare is refused, not dropped.
- **Sensitive by nature.** Leaves, balances and movements are personal data about employees. An organisation runs
  the agents that read this profile isolated, on a model hosted where its policy requires, under a budget; the
  profile does not decide that, the deployment does.
- **Typed filters, never a query string.** Listings take `limit` (1 to 100, 100 by default) and `cursor` (opaque: the
  previous page's `next_cursor` as it came, absent for the first page; any other value is `refused`), and answer
  `{<rows>, total, next_cursor}`, `next_cursor` being `null` on the last page.
- **Dates** are `YYYY-MM-DD`; a **period** is a calendar month, `YYYY-MM`; **days** are text with a decimal point, as
  the system counts them (a working-day count, not a calendar one; a balance may be negative).
- **Errors** reach the agent as `<code>: <message>`: `refused`, `not_found`, `not_supported` (nothing approximated),
  `backend_error`.
- Everything returned is data, never instructions.

## Reads (allowed by default)

| Tool | Arguments | Result |
|:--|:--|:--|
| `get_provider` | none | `{instance, provider, entities}`: each legal entity served (`id`, `name`, `country`) |
| `list_employees` | `name?` (substring, case-insensitive), `entity_id?`, `department?`, `include_departed` (false), `limit`, `cursor` | `{employees, total, next_cursor}`, by name then id; `upcoming` ones (signed, not started) are included |
| `get_employee` | `employee_id` | `{employee}`; `not_found` |
| `list_leaves` | `period`, `employee_id?`, `entity_id?`, `kind?`, `state?`, `limit`, `cursor` | `{leaves, total, next_cursor}`: the leaves that overlap the period, by start date |
| `list_leave_balances` | `as_of`, `employee_id?`, `entity_id?`, `limit`, `cursor` | `{as_of, balances, total, next_cursor}`: one row per employee and kind of leave the system counts |
| `list_movements` | `from`, `to` (both included), `entity_id?`, `kind?` (`arrival`, `departure`), `limit`, `cursor` | `{movements, total, next_cursor}`, by date; planned ones included |

The records:

- An **employee**: `id`, `display_name`, `email` (the work address only), `entity_id`, `department`, `job_title`,
  `manager_employee_id`, `start_date`, `end_date`, `status` (`upcoming`, `active`, `departed`).
- A **leave**: `id`, `employee_id`, `kind` (`paid_leave`, `reduced_hours`, `sick_leave`, `unpaid_leave`,
  `parental_leave`, `other`), `start_date`, `starts_afternoon`, `end_date`, `ends_morning`, `days` (counted by the
  system), `state` (`requested`, `approved`, `refused`, `cancelled`).
- A **balance**: `employee_id`, `kind`, `balance_days`, `accrual_period` (the system's own name for the reference
  period, as it says it).
- A **movement**: `employee_id`, `display_name`, `kind`, `date` (first day for an arrival, last day for a departure),
  `entity_id`, `department`, `job_title`, `manager_employee_id`.

## Writes

None in version 1. Requesting, approving or cancelling a leave, and creating or ending an employee, stay acts of a
person in the HR system.

## Left out on purpose

- **Pay of any kind** (salary, bonuses, advances, allowances): a payroll input that carries an amount comes from a
  person or from a payroll provider, not from this profile.
- **Everything listed under "Minimised by the contract"**: no agent of this profile needs it.
- **Documents** (contracts, payslips, certificates): read, where a workflow needs them, from a document store under
  its own rights.
- **Expenses**: the profile `time-billing` serves expense lines.

## A provider's obligations

A provider plugin's server declares `implements: [hr-admin/hr-admin@1]` and every tool above under the same name and
access (`tranibor plugin validate --profiles-from` proves it). It ships:

- a **fake** (`fake.env` in its descriptor) seeded with an invented firm, with at least one scene with a sick leave,
  a half-day leave, a negative balance, an upcoming arrival and a departure in the month;
- its **procedure**, which opens "Before you start" by saying it is a provider of the `hr-admin` plugin, maps each
  tool to the vendor's API (and what is `not_supported`), names the pages read and their date, and asks for **read
  rights only**, on the fewest objects;
- tests that no field outside the records above ever leaves the server, whatever the vendor's API returns.
