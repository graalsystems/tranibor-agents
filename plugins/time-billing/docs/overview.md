---
title: "Time and billing: the time-billing plugin and its providers"
sidebar_label: Time and billing
description: "The time-billing plugin: the time-billing/time-billing@1 profile, the contract any provider's server serves for a services company's time and billing system, and its providers."
profile: time-billing/time-billing@1
provider_labels: "boondmanager: BoondManager"
---

# Time and billing: the time-billing plugin and its providers

`time-billing` is a profile plugin (core ADR 0224): it declares what a server must serve to be a services company's time and billing system, whatever
the product behind it, and runs no server itself. A provider plugin brings a server that implements the profile;
`boondmanager` is the first.

## What the time-billing plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `time-billing/time-billing@1` | 14 reads (people, projects, orders and what remains, monthly activity reports, deliveries, invoices, absences, expense lines) and 5 governed writes (a draft invoice and its discard, the validation or rejection of an expense line and its reopening) |

Every write is under `human_approval`; no operation issues or sends an invoice. The full contract, with the arguments, the errors, the idempotence key and the compensation of every
tool, is [PROFILE.md](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/time-billing/profiles/PROFILE.md).

## Install

Install `time-billing` and a provider plugin, today `boondmanager`. Agents name the profile, never a product, so a provider can be
replaced without changing a workflow. Several instances of one profile (several companies, for example) are
distinguished by `get_provider`.
