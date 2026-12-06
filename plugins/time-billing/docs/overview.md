---
title: "Time and billing: the time-billing plugin"
sidebar_label: Time and billing
description: "The time-billing plugin: the time-billing/time-billing@1 profile (people, clients, projects, orders, timesheets, deliveries, invoices, absences, expense lines; draft invoices and expense-report validation under approval) and how a provider implements it."
profile: time-billing/time-billing@1
provider_labels: "boondmanager: BoondManager"
---

# Time and billing: the time-billing plugin

The contract any **time-and-billing system** (a professional-services automation tool) serves to the agents that
close a month of billable work and check the month's expenses. The work is split in two kinds of plugins:

- **`time-billing`, the profile plugin.** It declares the profile `time-billing/time-billing@1`: nineteen tools,
  their schemas and their governance floor. It runs no server and reaches no system on its own.
- **A provider plugin per system.** Each one runs one MCP server that implements `time-billing/time-billing@1` for
  one product, and ships the setup page of its connector. The first is `boondmanager`, for BoondManager.

## What the profile serves

| Part | Tools | Governance |
|:--|:--|:--|
| Who and for whom | `get_provider`, `list_people`, `get_person`, `list_clients`, `get_client`, `list_projects`, `get_project` | read |
| What was sold and what remains | `list_orders`, `get_order`, `list_deliveries` | read; the server computes what remains on an order |
| What was worked | `list_timesheets`, `get_timesheet`, `list_absences` | read; missing timesheets are listed |
| What was invoiced and spent | `list_invoices`, `get_invoice`, `list_expense_lines` | read |
| Drafts and validations | `create_invoice_draft`, `delete_invoice_draft`, `validate_expense_report` | write, **always under a person's approval**, idempotent through the platform's `action_key` |

No tool pays, transfers or reimburses, and no tool takes or returns a bank detail. A draft invoice is never issued
or sent by a tool. The full contract (arguments, records, errors, compensations, what is left out and why) is the
[profile page](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/time-billing/PROFILE.md).

## Install

1. **Install `time-billing`** in your organisation, from the console's **Plugins** page.
2. **Install a provider plugin** that implements the profile. The installer proves its server serves the profile:
   every tool, the same access, a governance never weaker, compatible schemas. Configure its connector from its
   setup page.
3. An agent names the profile, not the product, so the same agent works with whichever system the organisation
   runs, or with two at once (one instance per system or per legal entity: `get_provider` says which serves what).
