---
title: "HR administration: the hr-admin plugin"
sidebar_label: HR administration
description: "The hr-admin plugin: the hr-admin/hr-admin@1 profile (employees, leaves and balances, arrivals and departures), read only and minimised, and how a provider implements it."
profile: hr-admin/hr-admin@1
provider_labels: "lucca: Lucca"
---

# HR administration: the hr-admin plugin

The contract any **HR administration system** serves to the agents that prepare payroll inputs and arrival and
departure checklists. The work is split in two kinds of plugins:

- **`hr-admin`, the profile plugin.** It declares the profile `hr-admin/hr-admin@1`: six tools, all reads. It runs
  no server and reaches no system on its own.
- **A provider plugin per system.** Each one runs one MCP server that implements `hr-admin/hr-admin@1` for one
  product, and ships the setup page of its connector. The first is `lucca`, for Lucca (leave balances: not supported,
  Lucca serves no read of them).

## What the profile serves

| Part | Tools |
|:--|:--|
| Who | `get_provider`, `list_employees`, `get_employee` |
| Leaves | `list_leaves`, `list_leave_balances` |
| Arrivals and departures | `list_movements` |

Version 1 **writes nothing**, and serves the least payroll preparation needs: no pay, no bank detail, no
identification number, no birth date, no home address, no reason for a leave (a sick leave is its kind and its dates).
The data is still personal: run the agents that read it isolated, on a model hosted where your policy requires. The
full contract is the [profile page](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/hr-admin/PROFILE.md).

## Install

1. **Install `hr-admin`** in your organisation, from the console's **Plugins** page.
2. **Install a provider plugin** that implements the profile, and configure its connector with read rights only.
