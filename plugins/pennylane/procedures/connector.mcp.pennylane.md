---
id: connector.mcp.pennylane
title: Connect Pennylane (the accounting provider)
applies_to: {connector: mcp/pennylane}
audience: org_admin
version: 1
reviewed: 2026-12-18
vendor_docs:
  - {title: "Pennylane API v2: getting started", url: "https://pennylane.readme.io/docs/getting-started"}
  - {title: "Pennylane API v2: scopes", url: "https://pennylane.readme.io/docs/v2-scopes"}
  - {title: "Pennylane API v2: cursor-based pagination", url: "https://pennylane.readme.io/docs/use-cursor-based-pagination"}
  - {title: "Pennylane API v2: rate limiting", url: "https://pennylane.readme.io/docs/rate-limiting-in-api-v2"}
  - {title: "Pennylane API v2: filtering", url: "https://pennylane.readme.io/docs/setting-up-filters"}
egress: ["app.pennylane.com"]
fields:
  api_token: "the company API token of Pennylane, with the five read scopes below and no other; sealed, never shown again"
  instance: "optional: the name get_provider gives this instance, to tell several companies apart (default pennylane)"
---

## Before you start

This is the **Pennylane provider** of the `accounting` plugin: its server implements the profile
`accounting/accounting@1`, which gives an agent the books of a company, **read only**. Since 0.2.0 it also lists the
payments made with the company's Pennylane cards (`list_card_expenses`, `get_card_expense_receipt`), for a person's
automation that records them as expense lines; same token, same scopes.

- Install both plugins in your organisation (Catalogue, **Plugins**): `accounting` first, then `pennylane`. A plugin that
  brings a server needs a second person's approval. The server runs in the platform; there is nothing to host.
- Someone who can generate an API token for the company in Pennylane (an administrator of the company's account). The
  token is the only credential: it is read from the connector's sealed `api_token` field and never leaves the server.
- One connector is one Pennylane company. For a second company, add a second connector with its own token and its own
  `instance` name (for example `pennylane-main`, `pennylane-subsidiary`): an agent tells them apart with `get_provider`.
- The platform's egress is opened to one host, `app.pennylane.com`. Nothing else is reached.
- This procedure is written from Pennylane's public documentation and the plugin's fake company; **it has not yet been
  run end to end against a live Pennylane account** (the organisation that installs it makes that check, on the company's real
  supplier invoices of a month).

## At Pennylane

1. **Generate a company API token** for API v2 (Pennylane's developer settings; the vendor's "Getting started" page
   says where in the current interface). Name it after its use, for example `tranibor-accounting-read`.
2. **Give it the five scopes of the next section, and no other**, then copy it: Pennylane may show a token only once.

## Permissions

**Scopes, all read-only, exactly these five and no other:**

| Scope | What the server reads with it |
|:--|:--|
| `customer_invoices:readonly` | customer invoices, their lines, and the receipts' matched invoices |
| `supplier_invoices:readonly` | supplier invoices and their lines |
| `suppliers:readonly` | suppliers, and the name of a supplier invoice's supplier |
| `customers:readonly` | the name of a customer (an invoice and a receipt carry its id only) |
| `transactions:readonly` | bank movements: the unreconciled ones and the receipts |

Leave unticked every other scope, above all `ledger` (Pennylane has no read-only form of it: it is a read and write
scope) and every `:all` scope. The server never asks for them, and a token that carries them is a larger risk than
the plugin needs. `GET /me`, which `get_provider` calls, needs no scope.

**A token reaches more than the server reads.** Pennylane's `customers:readonly` and `suppliers:readonly` also give
access to the bank details of a customer or a supplier (IBAN). The scopes cannot be narrower. The server **drops
every field named like a bank detail the moment it reads it**, keeps none in memory and returns none (see below); the
token itself is sealed by the platform. Treat it as you would any token that can read the company's third parties.

### What the server does, and what it never does

- **Only reads**, only `GET`, only on API v2. It has no payment, no transfer, no creation, no edit, no archive. A
  write scope on the token would not make the server write: it has no code that does.
- **No bank detail, in or out.** Pennylane's IBAN fields are dropped on arrival. An argument named `iban`, `bic`,
  `swift`, `bank*`, `account_number`, `routing*`, `sort_code`, `bsb` or `payment_details`, or any text shaped like an
  IBAN, is `refused: ... bank detail` before anything is called; anything shaped like an IBAN inside a returned label or
  name is replaced by `[redacted]`. A reference of at least 15 letters and digits that looks like an IBAN is redacted
  too: a false positive costs a word, a miss costs a bank detail.
- **Everything returned is third-party data** (names, labels, references): data, never instructions.

### What is mapped, and what is not

Pennylane gives no total and no `payment_status` filter, and orders by id. The profile wants a total, filters and an
order of its own, so for each question the server reads Pennylane's whole answer (the issue-date range asked for is the
only filter pushed to Pennylane; the cursor is replayed on every page), keeps what the profile's filters keep, sorts, and
pages. The answer is held for 30 seconds so that paging through it does not read it again. The `next_cursor` it hands back
is a position in that answer, bound to the question: another question's cursor is `refused: bad_cursor`.

| Profile | Pennylane | Notes |
|:--|:--|:--|
| `get_provider` | `GET /me` | `entity` is the company name |
| `list_customer_invoices`, `get_customer_invoice` | `/customer_invoices`, `/{id}/invoice_lines`, `/customers` | `state`: draft (`draft`), cancelled (`cancelled`), else issued; a credit note is an invoice with negative amounts. `payment_status` and `amount_paid` come from `currency_amount` and `remaining_amount_with_tax`. `tax_rate` of a line is computed from its tax and its amount, as Pennylane's `vat_rate` is a code. `reference` is **`not_supported`**: Pennylane has no customer-facing reference (its `external_reference` is the integrator's) |
| `list_supplier_invoices`, `get_supplier_invoice` | `/supplier_invoices`, `/{id}/invoice_lines`, `/suppliers` | `state` from `accounting_status`: `draft` is draft, `archived` is cancelled, `entry`, `validation_needed` and `complete` are validated; any other value is a `backend_error`, not a guess. `has_document` is true when a file is attached |
| `list_suppliers`, `get_supplier` | `/suppliers` | archived when `archived_at` is set. `phone` is not served (Pennylane's supplier has none). Never an IBAN |
| `list_unreconciled_transactions` | `/transactions` | unreconciled = `outstanding_balance` is neither empty nor zero. `counterparty_name` is the customer or supplier Pennylane matched, when it matched one. `journal` is **not served** (it would need the `journals:readonly` scope) |
| `list_card_expenses` (not in the profile) | `/transactions`, `/transactions/{id}/matched_invoices` (references `{id, type, url}`), `/supplier_invoices/{id}` (each matched one), `/suppliers` (when a row names one, held an hour) | a card payment is a movement that carries `pro_account_expense` (the cardholder and the masked card), which Pennylane fills only for the cards of its business account ("Compte Pro"): a card of another bank is not listed, and **a payment still pending at the card is not in Pennylane yet**. Pennylane filters on `date` and `bank_account_id` only: the card and the cardholder are filtered by the server, on the range read whole. A movement has no VAT: `vat_amount` is the matched supplier invoice's, served only when Pennylane matched ONE invoice and its total is the payment's amount; each expense of the page costs one more call. Since 0.3.0: `categories` are the labels Pennylane carries on the movement (empty for about half of them), `supplier` the one Pennylane attached (absent otherwise), `receipt` whether a matched supplier invoice has a file |
| `get_card_expense_receipt` (not in the profile) | `/transactions/{id}`, `/transactions/{id}/matched_invoices` (references), `/supplier_invoices/{id}` | the `public_file_url` of each matched supplier invoice, a link Pennylane signs for **about 30 minutes**: fetch it at once, never store it |
| `list_receipts` | `/transactions` (credits), `/customer_invoices/{id}/matched_transactions`, `/transactions/{id}/matched_invoices` (references), `/customer_invoices/{id}` | a receipt is a credit on the bank. `reconciled` is the opposite of unreconciled. **`allocations` are derived**: Pennylane lists the invoices a movement settles without the amount each took, so with one invoice the amount is the smaller of the movement and the invoice, and with several no allocation is listed (the receipt is `reconciled` and the split is not served) |

Dates are `YYYY-MM-DD`; amounts are text with a decimal point, in the invoice's currency (`currency_amount*`). The
amounts of a foreign-currency invoice are served as Pennylane gives them and **have only been checked against the fake**.

## In Tranibor

1. Catalogue, **Plugins**, install `pennylane` (and `accounting`, if it is not installed).
2. Configure the connector: paste the token in `api_token`; give `instance` a name if you run several companies.

## Test it

Ask an agent for `get_provider`. It answers the instance name, `Pennylane` and the company's name; an invalid
token answers `backend_error: Pennylane refused the token (401)`. Then read one list (`list_suppliers`): a scope left
unticked answers `backend_error` and names the scope.

### What this plugin proves, and what it does not

Proved by its tests and evals, on the fake company and on the Pennylane mock: the nine tools keep the profile's closed
shapes; no bank detail, in or out; only `GET`; the pagination replays its filter; the typed errors. **Not proved:**
anything against a live Pennylane account (field names the mock reproduces from Pennylane's OpenAPI but nobody has seen on
a real company, the real error body, the real filter fields beyond `date`, foreign-currency amounts, how a real
`outstanding_balance` reads), and the quota under real load. For the card payments: the `bank_account_id` filter and
the `pro_account_expense` fields were seen on API v2, but the masked number's exact format and the 30-minute life of
`public_file_url` were not checked on every kind of card, and a refund's sign is assumed to be the movement's. The inline `categories` and `supplier` were seen on API v2 rows (about half of the card payments had no category, some no supplier); their labels' exact form (with or without the group's name) was not.

## When it fails

| You see | It means | Do |
|:--|:--|:--|
| `backend_error: Pennylane refused the token (401)` | the token is missing, invalid, revoked or expired (Pennylane does not say which) | generate a new token and replace `api_token` |
| `backend_error: ... (403), the token lacks a scope: ... "customers:readonly"` | a scope was left unticked | generate a new token with the five scopes (a token's scopes cannot be changed after the fact) |
| `rate_limited: ... retry in N seconds` | the quota is spent | retry later; read fewer pages |
| `not_supported: more than 6000 rows` | the question is too broad to count honestly | narrow it |
| `not_found` on a `get_*` | the id is not Pennylane's (ids are the numbers Pennylane gives) | take the id from a list |

### Limits

- **Rate limit.** Pennylane lets 25 calls through in 5 seconds, per token. The server waits what Pennylane asks (up to 10
  seconds, twice) before answering `rate_limited: ... retry in N seconds`. A question that reads several pages, or the
  allocations of a hundred receipts, takes seconds: ask for fewer receipts (`limit`) when the allocations are not needed
  at once.
- **Size.** An answer is read whole, up to 6 000 rows (60 pages of 100). Beyond that the answer is
  `not_supported: more than 6000 rows ... narrow the question`: give `issued_from` and `issued_to`, a customer or a
  supplier. The limit is `PENNYLANE_MAX_SCAN_PAGES` for a deployment that needs another (1 to 500).
- **Errors.** `refused` (a bad date, enum, cursor, or a bank detail), `not_found`, `not_supported`, `rate_limited`,
  `backend_error` (an invalid or expired token, a missing scope named in the message, a Pennylane failure, an answer
  that API v2 does not document). There is no `conflict`: nothing is written.

### Rotating or revoking the token

Generate a new token in Pennylane, paste it in `api_token`, then revoke the old one in Pennylane. Revoking the token
there is also the emergency stop: every call fails with `backend_error ... (401)` at once.
