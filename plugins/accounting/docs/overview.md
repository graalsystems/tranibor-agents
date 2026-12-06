---
title: "Accounting: the accounting plugin"
sidebar_label: Accounting
description: "The accounting plugin: the accounting/accounting@1 profile (customer invoices, payments received, unmatched bank transactions, supplier invoices, suppliers), read only, and how a provider implements it."
profile: accounting/accounting@1
provider_labels: "pennylane: Pennylane"
---

# Accounting: the accounting plugin

The contract any **accounting system** serves to the agents that chase unpaid invoices, check supplier invoices and
keep the supplier list. The work is split in two kinds of plugins:

- **`accounting`, the profile plugin.** It declares the profile `accounting/accounting@1`: nine tools, all reads,
  their schemas and their governance. It runs no server and reaches no system on its own.
- **A provider plugin per system.** Each one runs one MCP server that implements `accounting/accounting@1` for one
  product, and ships the setup page of its connector. The first is `pennylane`, for Pennylane.

## What the profile serves

| Part | Tools |
|:--|:--|
| The books an instance keeps | `get_provider` |
| Customers' side | `list_customer_invoices`, `get_customer_invoice`, `list_payments_received` |
| The bank | `list_unreconciled_transactions` (labels masked of any bank detail) |
| Suppliers' side | `list_supplier_invoices`, `get_supplier_invoice`, `list_suppliers`, `get_supplier` |

Version 1 **writes nothing**: no tool pays, approves for payment, transfers, reconciles or changes a bank detail, and
no tool takes or returns one. The full contract is the
[profile page](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/accounting/PROFILE.md).

## Install

1. **Install `accounting`** in your organisation, from the console's **Plugins** page.
2. **Install a provider plugin** that implements the profile, and configure its connector with read scopes only.
3. One instance keeps the books of one or more companies (`get_provider`); a company whose books live in another
   system is another instance, never approximated from this one.
