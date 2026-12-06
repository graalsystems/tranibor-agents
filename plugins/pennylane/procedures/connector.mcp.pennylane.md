---
id: connector.mcp.pennylane
title: Connect a company's books in Pennylane
applies_to: {connector: mcp/pennylane}
audience: org_admin
version: 1
reviewed: 2026-12-06
vendor_docs:
  - {title: "Pennylane API documentation (index of the guides and the reference)", url: "https://pennylane.readme.io/llms.txt"}
egress: ["app.pennylane.com"]
fields:
  api_token: "a company API token with the five read scopes of step 1 and no write scope, typed once"
---

## Before you start

This is the **Pennylane provider** of the `accounting` plugin: its server, `pennylane`, implements the profile
`accounting/accounting@1` from a company's books kept in Pennylane (Company API v2). The agents that use the profile
name the profile and never the provider. Install both plugins in your organisation (Catalogue, **Plugins**):
`accounting` first, then `pennylane`, which requires it. The server runs in the platform; there is nothing to
host. A plugin that brings a server waits for a second administrator's approval.

You also need:

- An administrator of the company in Pennylane, who can create an API token.
- One instance per company: a Pennylane company token reads the books of one company. A group with several
  companies in Pennylane installs one instance per company (each with its own token); a company kept in another
  system is not served by this one.
- This procedure was written from Pennylane's public API documentation (guides and reference pages, read on
  2026-12-02, listed under "Vendor documentation" at the end of this page) and proven against a fake built from
  them. It has **not** been run against a real company: see "What is not confirmed".

## At Pennylane

1. **A company API token with read scopes only.** In the company's settings, create an API token for the
   connector (for example `tranibor-accounting`) and give it these five scopes, and no other:
   `customer_invoices:readonly`, `customers:readonly`, `supplier_invoices:readonly`, `suppliers:readonly`,
   `transactions:readonly`. No write scope: the profile writes nothing, and the server only sends GET.
2. **Note when it expires**, if Pennylane gives it an expiry, so that it is rotated before.

## Permissions

- Reads: customer invoices (with their lines and the payments recorded on them), customers' names, bank
  transactions (to list payments received and what is not matched), supplier invoices (with their lines and
  whether the file is there), suppliers.
- Never: any write, any payment or payment approval, any matching, any bank detail. A supplier's `iban`, a
  customer's `billing_iban` and the bank accounts are never mapped; IBAN-shaped text in a label is masked
  (`[bank detail removed]`).

The five scopes above are the rights; a token with more is refused nothing by the server, but has more than it
needs.

### What each tool reads

| Tool | Pennylane API (v2) | Mapped | Not available |
|:--|:--|:--|:--|
| `get_provider` | `GET /me` | the token's company: id, name, country | the currency, when `/me` does not give it: `EUR` |
| `list_customer_invoices`, `get_customer_invoice` | `GET /customer_invoices`, `/{id}`, `/{id}/invoice_lines`, `/{id}/payments`, `GET /customers` (names) | number, customer, status (`draft`; `paid`; `cancelled`, `partially_cancelled`, `archived` → cancelled; something still due but less than the total → partially_paid; otherwise issued), credit notes (`credit_note`, a `credited_invoice` or a negative amount) with positive amounts, dates, amounts, `remaining_amount_with_tax`, `external_reference`, lines, payments | |
| `list_payments_received` | `GET /transactions` (amount above zero), `/transactions/{id}/matched_invoices` | incoming transactions of a customer, or matched to a customer invoice, with the invoices they settle | money in that no customer sent is left out |
| `list_unreconciled_transactions` | `GET /transactions` | those whose `outstanding_balance` is set and not zero; direction from the sign; the customer's or supplier's name | the bank account: never returned |
| `list_supplier_invoices`, `get_supplier_invoice` | `GET /supplier_invoices`, `/{id}`, `/{id}/invoice_lines`, `GET /suppliers` (names) | status (archived → cancelled; `fully_paid`, `paid_offline`, `payment_found` → paid; `partially_paid`; `to_be_processed` or an accounting status `draft` or `validation_needed` → received; otherwise approved), `has_document` (a file name or file URL), amounts, label | |
| `list_suppliers`, `get_supplier` | `GET /suppliers`, `/{id}` | name, `reg_no`, VAT number, country, e-mails | the IBAN: never; archived suppliers when the API marks them |

Listings walk Pennylane's cursor pages and send the same `filter` with every page (the cursor does not carry
it); dates are filtered at Pennylane and again in the server.

## In Tranibor

Install or configure the plugin and fill the connector:

| Field | Value |
|:--|:--|
| `api_token` | the token of step 1 (sealed, never shown again) |

An instance names itself with its connector name (`get_provider` answers it); name one per company, for example
`pennylane-boreal-fr`.

## Test it

The plugin's tests run every tool against the server's fake (an invented company with overdue invoices at several
ages, a transaction whose label carries an IBAN, and a supplier invoice without its file).

1. Ask the connector for `get_provider`: it names the company of the token.
2. `list_customer_invoices` with `overdue_on` set to today: the invoices are the ones Pennylane shows late.
3. `list_supplier_invoices` with `unpaid_only`: the amounts and files match Pennylane's supplier list.
4. `list_unreconciled_transactions` for last month: the lines are the ones Pennylane shows to match.

Nothing here writes: there is no first real write to watch.

### What is not confirmed

Not found in Pennylane's documentation, so not confirmed; the server's code says the same where it applies:

- The values of a customer invoice's `status` beyond those the reference shows (`draft`, `upcoming`, `late`,
  `paid`, `credit_note`…): an unknown value is read from what remains due.
- The values of a supplier invoice's `payment_status`: the mapping above lists those the server knows; an unknown
  one with an accounting status that is not `draft` or `validation_needed` reads as `approved`.
- That `outstanding_balance` is `null` when there is nothing to reconcile and `"0.0"` when everything is.
- Whether `GET /me` gives the company's country and currency.
- Whether suppliers carry an `archived_at`: `include_archived` has no effect until they do.
- The exact body of an error (`{"error", "status"}` in the reference, `{"error", "message"}` in a guide): the
  server reads both.

## When it fails

| Symptom | Cause | What to do |
|:--|:--|:--|
| `backend_error: Pennylane refused the token (missing, invalid or expired)` | a wrong, revoked or expired token | create a new token (step 1) and put it in `api_token` |
| `backend_error: the token lacks a scope: …` | one of the five scopes is missing | the message names it: add it, or create a token with the five |
| `backend_error: … more than 10000 rows; narrow the dates` | a listing without dates over a very large company | pass `issued_from` / `issued_to` |
| an empty answer with `company_id` | the id is not the token's company | use the instance of that company (`get_provider` on each) |

### Later: rotate or revoke

- To stop the connector at once: in Tranibor, delete the instance or uninstall `pennylane`, then revoke the token in
  Pennylane's settings.
- To rotate: create a new token with the same five scopes, put it in `api_token`, then revoke the old one.

The server reaches `app.pennylane.com` only.
