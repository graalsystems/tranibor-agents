# pennylane plugin

Pennylane as the books of a company, **read only**: its own MCP server on Pennylane's API v2, the first provider of the
`accounting` profile (`accounting/accounting@1`). The agents that use the profile name it, never
Pennylane, so a provider can change without a workflow changing. Pennylane's official MCP server was the reference for the
API's shape, not a dependency: its operations do not follow the profile, and the platform cannot classify their effects.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `pennylane` 0.3.3; requires `accounting` `>=0.1.0,<1.0.0`; core `>=0.34.3,<1.0.0` |
| Server descriptor | [`servers/pennylane.yaml`](servers/pennylane.yaml) | the image, `implements: [accounting/accounting@1]`, the nine reads with the profile's own schemas, the two card reads with their own closed schemas, egress `app.pennylane.com`, the fake |
| Server | [`server/`](server) | Python 3.12, `mcp`, `httpx`; built, signed (cosign, keyless) and published by CI |
| Procedure | [`procedures/connector.mcp.pennylane.md`](procedures/connector.mcp.pennylane.md) | the five read scopes of the token and no other, the mapping, the limits, the errors |
| Evals | [`server/evals/accounting-stories.yaml`](server/evals/accounting-stories.yaml) | twelve stories of a finance team, played on the fake by `server/tests/test_evals.py`, with the guards removed to prove they go red |

## What it does and does not

- Nine tools, all reads: `get_provider`, `list_customer_invoices`, `get_customer_invoice`, `list_receipts`,
  `list_unreconciled_transactions`, `list_supplier_invoices`, `get_supplier_invoice`, `list_suppliers`, `get_supplier`.
- **Since 0.2.0, two reads of its own** (in no profile; their contract is the descriptor's closed shapes), for a
  person's automation that records company card payments as expense lines (core ADR 0334):
  `list_card_expenses` (the payments made with the cards of Pennylane's business account, filtered by card, cardholder,
  dates and bank account, each with the VAT of the ONE supplier invoice Pennylane matched to it, and since 0.3.0 its
  categories, its supplier and whether a receipt is attached) and
  `get_card_expense_receipt` (that invoice's file, as a link Pennylane signs for about 30 minutes). No new scope:
  `transactions:readonly` and `supplier_invoices:readonly` are enough.
- **One credential**: a company API token with five read scopes (`customer_invoices`, `supplier_invoices`, `customers`,
  `suppliers`, `transactions`, all `:readonly`), sealed by the platform. Only `GET`, only `app.pennylane.com`.
- **No payment, no write, no bank detail.** An argument named or shaped like an IBAN or BIC is refused before anything
  is read; Pennylane's IBAN fields are dropped as they arrive; anything IBAN-shaped in a returned label becomes
  `[redacted]`. The profile's shapes are closed, so the core's validator proves no result can carry a bank field.
- Pennylane gives no total and no order of the profile's: the server reads the whole answer (60 pages of 100 at most,
  else `not_supported`) and pages it itself, with a cursor bound to the question.
- What Pennylane has no equivalent for is `not_supported`, never approximated (`reference` of a customer invoice).

## Tests

```sh
cd plugins/pennylane/server
uv sync --all-extras --dev
uv run ruff check . && uv run ruff format --check . && uv run mypy --strict src && uv run pytest -q
```

The suite plays the server on its fake company (the dialect of API v2, traps included: a cursor that forgets the filter, a
plain-text 429, IBANs in the data). `tests/test_against_mock.py` plays it on `pennylane-mock` (a realistic API v2 with
Boréal Conseil's 60 customer and 34 supplier invoices) and is skipped where the mock is not installed, CI included.

**Not proved**: anything against a live Pennylane account. See the procedure's last section.

## Versions

- **0.3.3** - the server declares `data_class: secret` (core ADR 0351): what it can return is human-resources, payroll, accounting and purchasing data. No tool changes. Requires core 0.34.3 or later, the first release whose plugin-server schema accepts `data_class`.
- **0.3.2** - a matched invoice is read where it lives. Pennylane's `/transactions/{id}/matched_invoices` lists
  references (`{id, type, url}`, `type` being `supplier` or `customer`), not the invoices: read as invoices, every
  matched movement looked unmatched. On a real account (213 card payments, October to December 2026) every row of
  `list_card_expenses` said `receipt: false` with no VAT, where 152 have a receipt and 108 a VAT once each reference
  is read at `/supplier_invoices/{id}`; `get_card_expense_receipt` returned no document and the `allocations` of
  `list_receipts` were empty for the same reason. One more call per matched invoice of the page's rows. The fake
  now answers references, as Pennylane does.
- **0.3.1** - the help of `api_token` ends with Pennylane's page on creating a company API token
  (https://pennylane.readme.io/docs/generating-my-api-token); a console that links the `https:` address ending a
  field's help (core S91-34) shows it as "Where to find it".
- **0.3.0** - each row of `list_card_expenses` gains `categories` (the labels of the categories Pennylane carries on
  the movement itself, in its order, empty when it has none: about half of the measured ones), `supplier` (`{id, name}`,
  only when Pennylane attached one; the names come from the list of suppliers, read once an hour and only when a row of
  the page names one) and `receipt` (true when a matched supplier invoice has a file). What the `purchases` profile's
  sync needs to write a month's recap. Proved on the fake and on `pennylane-mock` 0.5.0 (one card categorised, the
  other not, a payment with no supplier, a matched invoice with no file).
- **0.2.0** - `list_card_expenses` and `get_card_expense_receipt`. From what API v2 is measured to give: no card object
  and no card filter, so the movements of the range are read whole (date and bank account filtered by Pennylane) and the
  card ones kept here; a movement has no VAT, so it is the matched supplier invoice's, given only when that invoice's
  total is the payment; a payment still pending at the card is not in Pennylane. The fake company gains four card
  payments (no other read changes).
- **0.1.0** - the provider of `accounting/accounting@1`.

## Run it on the fake

```sh
PENNYLANE_FAKE=1 TRANIBOR_SERVER_TOKEN=dev-token uv run tranibor-pennylane   # MCP at :8080/mcp
```
