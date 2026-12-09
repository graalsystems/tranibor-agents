---
title: "HR administration: the hr-admin plugin and its providers"
sidebar_label: HR administration
description: "The hr-admin plugin: the hr-admin/hr-admin@1 profile, the contract any provider's server serves for a company's HR administration system. The providers today: lucca and boondmanager."
profile: hr-admin/hr-admin@1
provider_labels: "lucca: Lucca; boondmanager: BoondManager"
---

# HR administration: the hr-admin plugin and its providers

`hr-admin` is a profile plugin (core ADR 0224): it declares what a server must serve to be a company's HR administration system, whatever
the product behind it, and runs no server itself. A provider plugin brings a server that implements the profile.
The providers today are `lucca`, read only, on Lucca's public API, and `boondmanager`, read only, on BoondManager's REST API (also a time and billing provider); neither serves leave counters.

## What the hr-admin plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `hr-admin/hr-admin@1` | 5 reads (absences, leave counters, arrivals and departures, the variable elements of pay) and no write |

There is no salary, bank detail or medical detail anywhere in the profile. The full contract, with the arguments, the errors, the idempotence key and the compensation of every
tool, is [PROFILE.md](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/hr-admin/profiles/PROFILE.md).

## Install

Install `hr-admin` and a provider plugin: `lucca` or `boondmanager`, whose setup pages follow this one. Agents name the profile, never a product, so a provider can be
replaced without changing a workflow. Several instances of one profile (several companies, for example) are
distinguished by `get_provider`.
