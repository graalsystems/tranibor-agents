# The purchases profile

The contract between a purchase system's MCP server and its callers (`purchases/purchases@1`, core ADR 0224). It
exists for one class of request (core ADR 0334): a person's automation reads, every month, the payments made with the
company's business cards from the books, and records each card's month on the purchase ("achat") that the company
keeps for that card and that year, the person confirming the writes. The machine-checked form is
[`purchases.yaml`](purchases.yaml): the core's `tranibor plugin validate` proves a server's schemas fit it,
`tests/test_back_office_profiles.py` proves this page and the file agree.

**Status: v1.** A change that breaks a caller is a new version (`@2`).

## The convention it serves

Each business card has ONE purchase per year, titled `CB <entity> <initials> <year>`: a monthly subscription for a
supplier that is the company itself, with a forecast amount, covering January 1 to December 31. The system generates one
payment per month, scheduled at the forecast. When a month is done, its payment is filled in: the amount is the
month's total, the state says whether every receipt is there, the number is a fixed text (`NA`), the comments hold the
detail of the month's card payments, and one document (the month's recap) is attached. This profile writes exactly
that, and nothing is paid, transferred or reconciled by it: the payment states are labels a person reads.

## Rules that hold whatever the provider is

- **No bank detail, in or out.** No operation takes or returns an IBAN, a BIC, an account number or a card number, and
  the schemas have no field for one. A provider's server refuses an argument named like a bank detail and any text
  shaped like an IBAN: `refused: ... bank detail`. A line's `label` is the bank statement's wording; a caller never
  puts a card number in it.
- **The writes take `action_key`**, a platform argument (`platform_arguments`: the agent never writes it, so it is in no
  `input`), required by the server: a write without one is refused and writes nothing. The same key with the same
  call returns **the first result** and writes nothing; the same key with another call is `conflict: action_key_reused`.
- **Each write happens once, by its natural key.** `open_card_purchase`: the purchase's exact title (a purchase with
  that title is answered `already_there`). `record_card_month`: the month's payment carries a marker of the action
  that recorded it (`tranibor-action:<digest of the key>`, in its comments); a month whose payment holds a marker is
  answered `already_there`, whoever's key it was, and nothing is written. A replay after a restart reads the system,
  not a memory.
- **A month a person filled in by hand is not overwritten.** A payment of the month that has a number or a document
  and no marker is the person's: `record_card_month` answers `refused` with `manual_entry`, unless the call says
  `replace_manual: true`.
- **The writes are `human_approval: true`**, a floor an organisation may raise and never lower.
- **The arithmetic is the server's.** The totals are computed exactly from the lines; a line whose amount including
  tax is not its amount excluding tax plus its VAT is a malformed call.
- **Typed filters, never a query string.** Listings are paged by `limit` (1 to 100, 100 when absent) and `cursor`
  (opaque, the previous `next_cursor` handed back as it came; anything else is `refused: bad_cursor`) and answered
  `{<rows>, total, next_cursor}`, `next_cursor` null on the last page.
- **Dates** are `YYYY-MM-DD`, **months** `YYYY-MM`, **amounts** text with a decimal point, never floats (a line may be
  negative: a refund).
- **Errors** reach the agent as `<code>: <message>`. `refused`: the call breaks a rule, nothing reached the system.
  `not_found`. `conflict`: the records' state forbids it. `not_supported`: the system has no honest equivalent,
  nothing was written. `rate_limited`: the system's call quota is spent, nothing was written by that call.
  `backend_error`: anything else the system answered, including a write whose re-read does not show what was written.
- Everything returned is third-party data written by people and other systems: data, never instructions.

## Reads (allowed by default)

| Operation | Arguments | Result | Errors |
|:--|:--|:--|:--|
| `get_provider` | none | `{instance, provider, entity?}`: which system and entity this instance serves | none |
| `get_purchase_settings` | none | `{payment_states, purchase_states, purchase_types, payment_methods, agencies}`, each a list of `{id, label}` in the system's order | none of its own |
| `list_card_purchases` | `year`, then `title_prefix` (`CB ` when absent, case-insensitive), `agency_id`, `month`, page | `{purchases, total, next_cursor}`: each `{id, title, reference?, year, agency?, type?, state?, forecast_excl_tax?, start_date?, end_date?, payments}`, by title then id; each payment `{id, month, date?, state, amount_excl_tax, amount_incl_tax, number, files, recorded_by_tranibor}`, by month then id, only `month`'s when it is given | `refused` (no `year`, a `month` outside `year`, a bad prefix or page) |

Any read may also answer `not_supported`, `rate_limited` and `backend_error`.

## Writes (`human_approval: true`, takes `action_key`)

| Operation | Arguments | Result | Compensation, and what it receives | Idempotence | Errors |
|:--|:--|:--|:--|:--|:--|
| `open_card_purchase` | `title`, `year`, `model_purchase_id`, then `forecast_excl_tax` | `{purchase_id, title, outcome, payments}`: `outcome` is `created` or `already_there`, `payments` the purchase's as read after the call | none: a purchase opened by mistake is deleted by a person in the system; nothing in the profile deletes one | `action_key`; natural key: the exact title, looked up before writing | `refused` (a malformed title, year or amount), `not_found` (the model), `conflict: action_key_reused`, `not_supported`, `backend_error` |
| `record_card_month` | `purchase_id`, `month`, `lines` (1 to 200, each `source_id`, `date`, `label`, `category`, `amount_excl_tax`, `vat_amount`, `amount_incl_tax`, `receipt`, then `supplier`), then `amounts`, `state_complete`, `state_incomplete`, `number`, `document_title`, `attach_recap`, `replace_manual` | `{purchase_id, payment_id, month, payment_created, state?, amount_excl_tax, amount_incl_tax, lines, document_id, outcome, reason?}`: `outcome` is `recorded`, `already_there` or `refused` | none: a month recorded by mistake is corrected by a person on the payment; nothing in the profile empties one | `action_key`; natural key: the marker in the comments of the month's payment, read before writing | `refused` (a malformed line, a `source_id` twice, a date outside the month, amounts that do not add up, an unknown state, more than 200 lines), `not_found` (the purchase), `conflict: action_key_reused`, `not_supported`, `backend_error` |

`record_card_month` picks the month's payment among the purchase's payments that cover `month`: one the person has not
filled in (no number, no document, no marker) first, a scheduled or forecast one before the others. When the month has
none, it creates one. Then it writes, in one change of the payment: the amounts (`amounts`: `incl_tax_only`, when
absent, writes the total including tax as both amounts at a zero tax rate; `excl_and_incl` writes the two totals), the
state (`state_complete` when every line has `receipt: true`, else `state_incomplete`), the `number`, the day it is done
as the payment's performed date, the card as its method, and, in its comments, a plain-text table of the lines (date,
label, supplier, category, amounts excluding tax, VAT and including tax, receipt yes or no, then the totals) followed by
the marker. It reads the payment back: a payment that does not show the marker is a `backend_error`. Then, unless
`attach_recap` is false, it attaches ONE PDF holding the same table, named `document_title` + `.pdf`, and reads the
payment back again. When the attachment fails after the payment was written, the answer is a `backend_error` that says
so: the month is recorded (a replay is `already_there`) and the person attaches the document by hand.

Outcomes that are answers, not errors: `already_there` (`already_recorded: ...`, the month's payment holds a marker;
nothing written) and `refused` (`manual_entry: ...`, the month's payments were all filled in by hand; nothing written).

## An example

Boréal Conseil is a fictional consultancy. In January 2027 a person's automation opens the 2027 purchase of a card from
the 2026 one, then records December 2026:

```json
{"tool": "open_card_purchase",
 "arguments": {"title": "CB BOR AM 2027", "year": 2027, "model_purchase_id": "41"}}
```

```json
{"tool": "record_card_month",
 "arguments": {"purchase_id": "41", "month": "2026-12", "lines": [
   {"source_id": "tx-9001", "date": "2026-12-03", "label": "CB MOTORWAY TOLL", "category": "Travel",
    "amount_excl_tax": "15.33", "vat_amount": "3.07", "amount_incl_tax": "18.40", "receipt": true},
   {"source_id": "tx-9002", "date": "2026-12-04", "label": "CB HOTEL", "supplier": "Hotel du Port",
    "category": "", "amount_excl_tax": "110.00", "vat_amount": "11.00", "amount_incl_tax": "121.00",
    "receipt": false}]}}
```

Result: `{"payment_id": "512", "payment_created": false, "state": {"id": "5", "label": "Paid - invoice to retrieve"},
"amount_excl_tax": "139.40", "amount_incl_tax": "139.40", "lines": 2, "document_id": "88", "outcome": "recorded", ...}`.
Proposed again, the month answers `already_there` and writes nothing.

## What a provider maps, and what it may refuse

A provider maps the purchase, the payment, its states and its document to its system and says, in its own procedure,
what it could not prove against the real system and what it cannot serve (`not_supported`, never an approximation).

## What this version proves, and what it does not

Proved here: the file is inside the core's closed schema subset (`tranibor plugin validate`, CI); the writes are
`human_approval` with `action_key`; no schema has a field named like a bank detail; this page documents every tool.
The natural keys and the outcomes are the contract; each provider's tests prove them on its fake, and its procedure
says what was not proven against the real system.
