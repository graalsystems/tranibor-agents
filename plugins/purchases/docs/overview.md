---
title: "Purchases: the purchases plugin and its providers"
sidebar_label: Purchases
description: "The purchases plugin: the purchases/purchases@1 profile, the contract a server serves so that a sync records the monthly card payments of business cards on the payments of yearly purchases. The provider today: boondmanager."
profile: purchases/purchases@1
provider_labels: "boondmanager: BoondManager"
---

# Purchases: the purchases plugin and its providers

`purchases` is a profile plugin (core ADR 0224): it declares what a server must serve so that a sync, typically a
person's automation (core ADR 0334), records each month of a company's business card payments on the purchase the
company keeps for that card and that year, whatever the product behind it. It runs no server itself. The provider
today is `boondmanager`, on BoondManager's REST API (also a time and billing, an HR administration, a CRM and an
expense report provider).

## What the purchases plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `purchases/purchases@1` | 3 reads (which system, its settings, the card purchases of a year with their monthly payments) and 2 governed writes: `open_card_purchase` opens a year's purchase from last year's, `record_card_month` records one month on its payment (amounts, state, a recap table and one recap PDF), each at most once |

There is no bank detail and no card number anywhere in the profile, and nothing is paid. A month a person already
filled in by hand is never overwritten unless the call says so. The full contract, with the arguments, the errors and
the idempotence of every tool, is [PROFILE.md](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/purchases/profiles/PROFILE.md).

## Install

Install `purchases` and a provider plugin, `boondmanager`, whose setup page follows this one. Automations name the
profile, never a product, so a provider can be replaced without changing them. Several instances of one profile
(several companies, for example) are distinguished by `get_provider`.
