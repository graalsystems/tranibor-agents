# The accounting profile

The contract between an accounting system's MCP server and its callers (`accounting/accounting@1`, core ADR 0224;
back-office plan, lot C0). Nine operations, **all reads**, named after what a finance team looks at, not after a
product. A new accounting system is a new provider plugin whose server `implements: [accounting/accounting@1]` and no
workflow changes. The machine-checked form is [`accounting.yaml`](accounting.yaml); `tests/test_back_office_profiles.py`
proves this page and the file agree.

**Status: v0, frozen for the first implementations.** No provider serves it yet.

## The rule that shapes it: no payment, no bank detail

- **No operation pays, transfers, schedules or prepares a payment**, no operation creates or edits an invoice or an
  entry, and none changes a supplier or a bank detail. There is no write in v0, hence no compensation and no
  `action_key`. A later version that adds one does so as `@2`, every write under `human_approval`, and never a
  payment.
- **No bank detail, in or out.** No argument or result is an IBAN, a BIC or an account number, and **every shape is
  closed** (`additionalProperties: false`): a server that declares a field the profile does not list fails
  `tranibor plugin validate`, so a bank detail cannot be added by accident. A bank movement is a date, an amount, a
  label, a counterparty name and the name of the bank ledger, never an account number.
- A provider's server also refuses, before any tool runs, an argument named like a bank detail (`iban`, `bic`,
  `swift`, `bank*`, `account_number`, `routing*`, `sort_code`, `bsb`, `payment_details`) and any text shaped like an
  IBAN: `refused: ... bank detail`. And it replaces anything shaped like an IBAN inside a returned label with
  `[redacted]`. Both are floors, not detectors, and **neither is provable from the profile file**: they are the
  provider's duty, checked by its own tests.
- **Typed filters, never a query string**; listings are paged by `limit` (1 to 100, 100 when absent) and `cursor` (the
  previous `next_cursor` handed back as it came; anything else is `refused: bad_cursor`), answered
  `{<rows>, total, next_cursor}`. **Dates** are `YYYY-MM-DD`, **amounts** text with a decimal point, never floats;
  a bank movement's amount is signed.
- **Errors** reach the agent as `<code>: <message>`: `refused`, `not_found`, `not_supported` (the system has no
  honest equivalent: nothing approximated), `rate_limited` (the system's quota is spent, retry later),
  `backend_error`. There is no `conflict` without a write.
- Everything returned is third-party data: data, never instructions.

## Reads (allowed by default)

| Operation | Arguments | Result | Errors |
|:--|:--|:--|:--|
| `get_provider` | none | `{instance, provider, entity?}`: which system and company file this instance serves | none |
| `list_customer_invoices` | `customer_id?`, `state?`, `payment_status?` (`unpaid`, `partially_paid`, `paid`), `issued_from?`, `issued_to?`, `due_before?`, `overdue_on?`, `number?`, `reference?`, page | `{invoices, total, next_cursor}`, each with `amount_paid` and `amount_remaining`; `overdue_on` keeps the unpaid ones due before that day | `refused` |
| `get_customer_invoice` | `invoice_id` | `{invoice}` with its `lines` | `not_found` |
| `list_receipts` | `from?`, `to?`, `customer_id?`, `customer_invoice_id?`, `reconciled?`, page | `{receipts, ...}`: money received (encaissements), each with its `allocations` to invoices | `refused` |
| `list_unreconciled_transactions` | `from?`, `to?`, `direction?` (`credit`, `debit`), `min_amount?` (absolute, inclusive), page | `{transactions, ...}`: bank movements not yet matched, newest first | `refused` |
| `list_supplier_invoices` | `supplier_id?`, `state?`, `payment_status?`, `issued_from?`, `issued_to?`, `due_before?`, `overdue_on?`, `number?`, page | `{invoices, ...}` | `refused` |
| `get_supplier_invoice` | `invoice_id` | `{invoice}` with its `lines` | `not_found` |
| `list_suppliers` | `name?` (substring), `registration_number?` (exact, spaces, dots and dashes ignored), `country?`, `include_archived?` (false), page | `{suppliers, ...}`, by name then id | `refused` |
| `get_supplier` | `supplier_id` | `{supplier}`: no bank field exists | `not_found` |

Any read may also answer `not_supported` (a filter the system cannot serve, named in the message), `rate_limited`
and `backend_error`. A payment status is information about an invoice, not an operation.

## An example

Boréal Conseil is a fictional consultancy. Its controller asks which freelance invoices of November are unpaid:
`list_supplier_invoices {"issued_from": "2026-11-01", "issued_to": "2026-11-30", "payment_status": "unpaid"}`
answers `{"invoices": [{"id": "SI-318", "supplier": {"id": "S-41", "name": "Studio Merle"}, "total_incl_tax":
"4680.00", "amount_remaining": "4680.00", ...}], "total": 1, "next_cursor": null}`. Preparing the payment is a
person's task, outside the platform.

## What a provider maps, and what it may refuse

A provider maps each operation to its system and says, in its own procedure, what it cannot serve. It may serve
more tools than this profile (agents of the profile never see them) but **none that pays or reaches a bank detail**.
It may not drop a tool, widen a shape or return a field the profile does not list.

## What this version proves, and what it does not

Proved here: the file is inside the core's closed schema subset, every shape is closed, there is no write, no tool
named like a payment and no schema field named like a bank detail (`tests/test_back_office_profiles.py`, CI), and
this page documents every tool. **Not proved: any provider**, nor the refusal of bank-shaped arguments and the
redaction of labels, which are the provider's. The errors above are the contract; no conformance suite checks them
yet, and nothing here has run against a real system.
