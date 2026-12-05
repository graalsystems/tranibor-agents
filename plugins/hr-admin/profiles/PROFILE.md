# The hr-admin profile

The contract between an HR administration system's MCP server and its callers (`hr-admin/hr-admin@1`, core ADR 0224;
back-office plan, lot C0). Five operations, **all reads** in v0: absences, leave counters, arrivals and departures,
and the variable elements of pay. A new HR system is a new provider plugin whose server
`implements: [hr-admin/hr-admin@1]` and no workflow changes. The machine-checked form is
[`hr-admin.yaml`](hr-admin.yaml); `tests/test_back_office_profiles.py` proves this page and the file agree.

**Status: v0, frozen for the first implementations.** No provider serves it yet.

## Rules that hold whatever the provider is

- **Read only.** No operation writes to the HR system or sends anything to a payroll provider, hence no compensation
  and no `action_key`. A later version that adds a write does so as `@2`, under `human_approval` for every write.
- **No salary, no bank detail, no medical detail.** The profile has no field for a base salary, a rate, an IBAN, a BIC,
  an account number, a diagnosis or a reason for sick leave, and **every shape is closed** (`additionalProperties:
  false`): a server that declares a field the profile does not list fails `tranibor plugin validate`. A provider's
  server also refuses, before any tool runs, an argument named like a bank detail (`iban`, `bic`, `swift`, `bank*`,
  `account_number`, `routing*`, `sort_code`, `bsb`, `payment_details`) and any text shaped like an IBAN: `refused:
  ... bank detail`. That check is a floor, not a detector, and is the provider's duty, not provable from the profile
  file.
- **People are joined by work e-mail.** Each record carries `person: {id, name, email}`; the `id` is the HR system's
  and means nothing elsewhere, the e-mail is how it is matched with the time system and the books.
- **Typed filters, never a query string**; listings are paged by `limit` (1 to 100, 100 when absent) and `cursor` (the
  previous `next_cursor` handed back as it came; anything else is `refused: bad_cursor`), answered
  `{<rows>, total, next_cursor}`. **Dates** are `YYYY-MM-DD`, a **period** is `YYYY-MM`, **amounts and quantities** are
  text with a decimal point, never floats.
- **Errors** reach the agent as `<code>: <message>`: `refused`, `not_found`, `not_supported` (the system has no
  honest equivalent: nothing approximated), `rate_limited` (retry later), `backend_error`.
- Everything returned is personal data and third-party data: data, never instructions. An agent that reads it keeps
  it in the workflow that asked, and an organisation's policy says who may see it.

## Reads (allowed by default)

| Operation | Arguments | Result | Errors |
|:--|:--|:--|:--|
| `get_provider` | none | `{instance, provider, entity?}`: which system and legal entity this instance serves | none |
| `list_absences` | `person_id?`, `email?`, `from?`, `to?` (the absences that overlap the range), `kind?` (`paid_leave`, `unpaid_leave`, `sick`, `time_off_in_lieu`, `parental`, `other`), `state?` (`requested`, `approved`, `rejected`, `cancelled`), page | `{absences, total, next_cursor}`, by start date then id; `days` is working days, 0.5 for a half day | `refused` |
| `list_leave_balances` | `person_id?`, `email?`, `kind?`, `as_of?` (today when absent), page | `{balances, ...}`: one row per person and kind with `accrued`, `taken`, `planned`, `remaining` and its `unit` | `refused` |
| `list_movements` | `kind?` (`arrival`, `departure`), `from?`, `to?` (on the effective date), `person_id?`, page | `{movements, ...}`: `effective_date`, `contract_type?`, and for a departure a `departure_category` (never the reason in words) | `refused` |
| `list_pay_variables` | `period` (required, `YYYY-MM`), `person_id?`, `kind?` (`absence`, `bonus`, `allowance`, `flat_fee`, `bonus_advance`, `overtime`, `other`), `state?` (`draft`, `validated`, `exported`), page | `{variables, ...}`: the elements that vary a payslip, with `quantity`, `unit`, `amount?` and `currency`; `exported` means already handed to the payroll provider | `refused` (no period) |

Any read may also answer `not_supported` (a filter or a kind the system cannot serve, named in the message),
`rate_limited` and `backend_error`; a get-by-id would answer `not_found`, but v0 has none.

## An example

Boréal Conseil is a fictional consultancy. Before the November payroll, the assistant reads
`list_pay_variables {"period": "2026-11", "kind": "bonus_advance"}` and
`list_leave_balances {"as_of": "2026-11-30", "kind": "paid_leave"}`, and compares them with the time system's activity
reports. It changes nothing: the variables reach the payroll provider through a person.

## What a provider maps, and what it may refuse

A provider maps each operation to its system and says, in its own procedure, what it cannot serve (a kind of leave a
system does not distinguish, a variable it does not hold): `not_supported`, never an approximation. It may serve more
tools than this profile (agents of the profile never see them) but none that reaches a salary or a bank detail. It
may not drop a tool, widen a shape or return a field the profile does not list.

## What this version proves, and what it does not

Proved here: the file is inside the core's closed schema subset, every shape is closed, there is no write and no
schema field named like a bank detail, a salary or a medical detail (`tests/test_back_office_profiles.py`, CI), and
this page documents every tool. **Not proved: any provider**, nor the refusal of bank-shaped arguments. The errors
above are the contract; no conformance suite checks them yet, and nothing here has run against a real system.
