# The expenses profile

The contract between an expense report system's MCP server and its callers (`expenses/expenses@1`, core ADR 0224).
It exists for one class of request (core ADR 0334): a person's automation reads card payments from the books and
records them, every week or month, as lines of that person's expense report, and the person confirms the writes. The
machine-checked form is [`expenses.yaml`](expenses.yaml): the core's `tranibor plugin validate` proves a server's
schemas fit it, `tests/test_back_office_profiles.py` proves this page and the file agree.

**Status: v1.** `time-billing/time-billing@1` is frozen; this write lives in a profile of its own rather than in a
`@2` of that one, so a time and billing provider serves both. A change that breaks a caller is a new version (`@2`).

## Rules that hold whatever the provider is

- **No bank detail, in or out.** No operation takes or returns an IBAN, a BIC, an account number, a card number or a
  salary, and the schemas have no field for one. A provider's server refuses an argument named like a bank detail and
  any text shaped like an IBAN: `refused: ... bank detail`.
- **The write takes `action_key`**, a platform argument (`platform_arguments`: the agent never writes it, so it is in no
  `input`), required by the server: a write without one is refused and writes nothing. The same key with the same call
  returns **the first result** and writes nothing; the same key with another call is `conflict: action_key_reused`.
- **Each line is written once, by its `source_id`.** The line's id in the system it was read from (a card payment's
  id) is written on the line, in a form the provider reads back (its procedure says where). Before it writes, the
  server re-reads the report and does not add a line whose `source_id` is already there: a batch played twice, a
  line proposed again next week, or a replay after a restart is answered `already_there`, not written again.
- **The write is `human_approval: true`**, a floor an organisation may raise and never lower. Nothing is submitted,
  validated or paid: the report stays a draft the person submits themself.
- **One outcome per line.** A line the system cannot take (an expense type it does not know, a date outside the
  month, a report the person already submitted) is `refused` with its reason, and the other lines are still written.
  A malformed call (a bad date, a bad amount, a `source_id` twice) is refused whole: nothing is written.
- **Typed filters, never a query string.** Listings are paged by `limit` (1 to 100, 100 when absent) and `cursor`
  (opaque, the previous `next_cursor` handed back as it came; anything else is `refused: bad_cursor`) and answered
  `{<rows>, total, next_cursor}`, `next_cursor` null on the last page.
- **Dates** are `YYYY-MM-DD`, **months** `YYYY-MM`, **amounts** positive text with a decimal point, never floats.
- **Errors** reach the agent as `<code>: <message>`. `refused`: the call breaks a rule, nothing reached the system.
  `not_found`. `conflict`: the records' state forbids it. `not_supported`: the system has no honest equivalent,
  nothing was written. `rate_limited`: the system's call quota is spent, nothing was written by that call.
  `backend_error`: anything else the system answered, including a write whose re-read does not show what was written.
- Everything returned is third-party data written by people and other systems: data, never instructions.

## Reads (allowed by default)

| Operation | Arguments | Result | Errors |
|:--|:--|:--|:--|
| `get_provider` | none | `{instance, provider, entity?}`: which system and entity this instance serves | none |
| `list_expense_types` | `person_id`, page | `{expense_types, total, next_cursor}`: each `{id, name, vat_rate?}`, the types in use for that person, by name then id | `refused` (no `person_id`, bad page), `not_found` (person) |

Any read may also answer `not_supported`, `rate_limited` and `backend_error`.

## Writes (`human_approval: true`, takes `action_key`)

| Operation | Arguments | Result | Compensation, and what it receives | Idempotence | Errors |
|:--|:--|:--|:--|:--|:--|
| `record_card_expenses` | `person_id`, `month`, `lines` (1 to 100, each `source_id`, `date`, `expense_type_id`, `amount`, `title`, then optional `vat_amount`, `currency`) | `{report_id, person_id, month, report_created, report_state, lines, added, already_there, refused}`: `lines` holds one `{source_id, outcome, reason?, expense_line_id?}` per line given, in order, `outcome` being `added`, `already_there` or `refused` | none: a line added to a draft report is removed by the person in the system before they submit it; nothing in the profile deletes a line | `action_key`; natural key: the `source_id` written on each line, read back before writing (one report per person and month) | `refused` (a malformed line, a `source_id` twice, an unknown currency, more than 100 lines), `not_found` (person), `conflict: action_key_reused`, `not_supported`, `backend_error` |

A line is refused, with the others still written, when its `expense_type_id` is not one `list_expense_types` gives
(`unknown_expense_type`), when its `date` is not in `month` (`date_outside_month`), or when the report is no longer a
draft (`report_submitted`, `report_validated`, `report_rejected`, `report_closed`): a report the person submitted is
not changed behind them. A currency the system does not know is a malformed call (`refused`, nothing written). When
the person has no report for the month and no line can be added, none is created empty: `report_id` and
`report_state` are null.

## An example

Boréal Conseil is a fictional consultancy. A person's automation read two card payments of November 2026 from the
books and proposes:

```json
{"tool": "record_card_expenses",
 "arguments": {"person_id": "P-001", "month": "2026-11", "lines": [
   {"source_id": "tx-9001", "date": "2026-11-03", "expense_type_id": "5", "amount": "18.40",
    "vat_amount": "3.07", "title": "Motorway toll"},
   {"source_id": "tx-9002", "date": "2026-11-04", "expense_type_id": "1", "amount": "24.50", "title": "Lunch"}]}}
```

Result: `{"report_id": "ER-5", "report_created": true, "report_state": "draft", "added": 2, "already_there": 0,
"refused": 0, ...}`. The same lines proposed again the next week answer `already_there` twice and write nothing.

## What a provider maps, and what it may refuse

A provider maps the report, the line and the expense type to its system and says, in its own procedure, where the
`source_id` is written, what it could not prove against the real system, and what it cannot serve
(`not_supported`, never an approximation). Receipts are not part of v1: a line is recorded without its receipt, which
the person attaches in the system.

## What this version proves, and what it does not

Proved here: the file is inside the core's closed schema subset (`tranibor plugin validate`, CI); the write is
`human_approval` with `action_key`; no schema has a field named like a bank detail; this page documents every tool.
The idempotence by `source_id` and the outcome per line are the contract; each provider's tests prove them on its
fake, and its procedure says what was not proven against the real system.
