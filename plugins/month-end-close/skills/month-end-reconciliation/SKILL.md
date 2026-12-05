---
name: month-end-reconciliation
description: How to draft the explanation of a month-end reconciliation exception without inventing a fact - what the reconciliation classes mean, why a cause is a hypothesis, and why a proposed entry is text. Use when explaining one exception for its owner.
---

# Explaining a reconciliation exception

## 1. The four classes

| Class | What the reconciliation saw | What to check first |
|:--|:--|:--|
| `amount_mismatch` | the invoice and the ledger entry match on reference and counterparty, not on amount | a partial payment, a discount or a credit note not yet booked, a rounding or exchange difference |
| `missing_in_ledger` | an invoice with no ledger entry | an invoice received but not posted, posted to another period, or posted under another reference |
| `missing_in_invoices` | a ledger entry with no invoice | a payment or accrual with no document yet, a document not received, a wrong counterparty |
| `duplicate` | the same document twice | a double posting, or a re-issued document that replaced the first |

The amount's sign is the reconciliation's: do not flip it.

## 2. A cause is a hypothesis

The work item holds the exception, not the documents. A sentence about what happened to the invoice is a guess
unless the fields say it. Write "possible: ..." and the one check that would settle it. A confident explanation
that the owner has no way to verify is worse than a question.

## 3. An entry is text

A proposed entry names the debit, the credit, the amount as given, the counterparty and a narrative. Accounts the
fields do not name stay `<to confirm>`. It is never posted by this platform: whoever owns the account makes the
entry in the accounting system, and the answer `to_regularise` only says that one is needed.

## 4. The owner decides

Three answers exist: `justified`, `to_regularise`, `contested`. Never write one of them as the conclusion of the
draft: end with the questions the owner must answer to choose.
