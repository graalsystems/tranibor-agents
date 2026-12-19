---
title: "Expense reports: the expenses plugin and its providers"
sidebar_label: Expense reports
description: "The expenses plugin: the expenses/expenses@1 profile, the contract a server serves so that a sync records expense lines into a person's monthly expense report. The provider today: boondmanager."
profile: expenses/expenses@1
provider_labels: "boondmanager: BoondManager"
---

# Expense reports: the expenses plugin and its providers

`expenses` is a profile plugin (core ADR 0224): it declares what a server must serve so that a sync, typically a
person's automation (core ADR 0334), records expense lines into that person's monthly expense report, whatever the
product behind it. It runs no server itself. The provider today is `boondmanager`, on BoondManager's REST API (also a
time and billing and an HR administration provider).

## What the expenses plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `expenses/expenses@1` | 2 reads (which system, the expense types a person may use) and 1 governed write, `record_card_expenses`, that adds lines to a person's monthly report, each line once by its source id, with an outcome per line |

There is no bank detail and no card number anywhere in the profile, and nothing is submitted, validated or paid: the
report stays a draft the person submits. The full contract, with the arguments, the errors and the idempotence of
every tool, is [PROFILE.md](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/expenses/profiles/PROFILE.md).

## Install

Install `expenses` and a provider plugin, `boondmanager`, whose setup page follows this one. Agents and automations
name the profile, never a product, so a provider can be replaced without changing them. Several instances of one
profile (several companies, for example) are distinguished by `get_provider`.
