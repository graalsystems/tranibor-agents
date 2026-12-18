---
title: "CRM: the crm plugin and its providers"
sidebar_label: CRM
description: "The crm plugin: the crm/crm@1 profile, the contract any provider's server serves for a services company's CRM. The provider today: boondmanager."
profile: crm/crm@1
provider_labels: "boondmanager: BoondManager"
---

# CRM: the crm plugin and its providers

`crm` is a profile plugin (core ADR 0224): it declares what a server must serve to be a services company's CRM,
whatever the product behind it, and runs no server itself. A provider plugin brings a server that implements the
profile. The provider today is `boondmanager`, on BoondManager's REST API (also a time and billing provider and an HR
administration provider).

## What the crm plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `crm/crm@1` | 9 reads (companies, contacts, opportunities, activities and their kinds) and 1 governed write with its compensation (log an activity on a contact or an opportunity, delete it) |

A contact carries a name, a job title, a department and a work e-mail, and nothing else about the person; there is no
bank detail anywhere in the profile. The full contract, with the arguments, the errors, the idempotence key and the
compensation of every tool, is
[PROFILE.md](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/crm/profiles/PROFILE.md).

## Install

Install `crm` and a provider plugin: `boondmanager`, whose setup page follows this one. Agents name the profile, never
a product, so a provider can be replaced without changing a workflow. Several instances of one profile (several
companies, for example) are distinguished by `get_provider`.
