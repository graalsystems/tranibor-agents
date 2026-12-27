---
title: "Infrastructure: the infrastructure plugin"
sidebar_label: Infrastructure
description: "The infrastructure plugin: the overview and maintenance profiles and the infrastructure-guide agent, which answers what is there, whether it runs and what depends on what."
profile: infrastructure/overview@1
provider_labels: ""
---

# Infrastructure: the infrastructure plugin

Questions about the infrastructure in place, answered from what was last observed.

- **The profile** `infrastructure/overview@1`, read-only: environments and assets, whether they run, what
  waits for care and what depends on what.
- **The profile** `infrastructure/maintenance@1`, optional: what a maintenance would do, and that maintenance,
  which always waits for a person's approval.
- **The agent** `infrastructure-guide` only reads. It says how old the observation is, does not read `unknown`
  as healthy, keeps upkeep apart from failures, names the asset ids it relied on and says what the caller may
  not read. Asked to install updates, it explains the plan and starts nothing; with no maintenance source, it
  says so.

## Providers

This repository has no provider yet. A provider is a server that implements one profile or both; the plugin's
[conformance suites](https://github.com/graalsystems/tranibor-agents/tree/main/plugins/infrastructure/conformance)
check it against a fake.

## Install

Install `infrastructure` from the console's **Plugins** page, then a provider plugin, and configure its
connector. With several sources, the agent reads `get_provider` on each instance first.

## Go further

- [Profiles and providers](https://graal.systems/en/docs/agentic-platform/build/plugins#profiles-and-providers)
- The profiles, tool by tool:
  [`plugins/infrastructure/profiles`](https://github.com/graalsystems/tranibor-agents/tree/main/plugins/infrastructure/profiles).
