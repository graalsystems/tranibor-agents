---
title: "Accounting: the accounting plugin and its providers"
sidebar_label: Accounting
description: "The accounting plugin: the accounting/accounting@1 profile, the contract any provider's server serves for a company's books. Provider: Pennylane."
profile: accounting/accounting@1
provider_labels: "pennylane: Pennylane"
---

# Accounting: the accounting plugin and its providers

`accounting` is a profile plugin (core ADR 0224): it declares what a server must serve to be a company's books, whatever
the product behind it, and runs no server itself. A provider plugin brings a server that implements the profile.
The provider today is `pennylane`, read only, on Pennylane's API v2.

## What the accounting plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `accounting/accounting@1` | 9 reads (customer invoices, receipts, unreconciled bank movements, supplier invoices, suppliers) and no write |

There is no payment operation and no bank detail, anywhere in the profile. The full contract, with the arguments, the errors, the idempotence key and the compensation of every
tool, is [PROFILE.md](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/accounting/profiles/PROFILE.md).

## Install

Install `accounting` and a provider plugin: `pennylane`, whose setup page follows this one. Agents name the profile, never a product, so a provider can be
replaced without changing a workflow. Several instances of one profile (several companies, for example) are
distinguished by `get_provider`.
