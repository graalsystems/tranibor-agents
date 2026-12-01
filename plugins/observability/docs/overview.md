---
title: "Observability: the observability plugin and its providers"
sidebar_label: Observability
description: "The observability plugin: the observability/observability@1 profile, the alert-triage agent, its skill, template and evals, the provider that serves it (Grafana), and how to install them, one stack or several."
profile: observability/observability@1
provider_labels: "observability-grafana: Grafana"
---

# Observability: the observability plugin and its providers

Firing alerts triaged for the person on call: grouped by cause, with queries as evidence, and a silence or an
escalation proposed for a person to decide. The work is split in two kinds of plugins:

- **`observability`, the profile plugin.** It declares the profile `observability/observability@1` (what any
  observability server must serve) and carries everything that does not depend on the stack: the agent, its
  skill, the template and the evals. It runs no server and reaches no system on its own.
- **A provider plugin per stack**, today `observability-grafana`. It runs one MCP server that implements
  `observability/observability@1` and ships the setup page of its connector.

You install `observability` and a provider. The agent names the profile, never a stack.

## What the observability plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `observability/observability@1` | 13 tools: reads (`get_provider`, firing alerts, alert rules, silences, sources, bounded metric and log queries, dashboards, annotations) and the writes `create_silence`, `expire_silence` and `add_annotation`, with their governance floor |
| Agent | `alert-triage` | groups firing alerts by cause, finds the likely cause with queries as evidence, proposes a silence or an escalation |
| Skill | `alert-triage` | grouping, USE and RED signals, flapping, silence hygiene |
| Template | `alert-triage` | alert, triage (the agent), review (the people of `on-call`), done |
| Evals | `evals/alert-triage.yaml` | instruction checks, and live cases on a provider's fake |
| Conformance suite | `conformance/` | the tests a provider's server runs against itself to prove it serves the profile |

The governance floor is the profile's, and a provider may raise it, never lower it: a silence hides alerts from
people, so `create_silence` always waits for a person's approval, and `expire_silence` undoes it, only for a
silence the server created. The profile leaves out creating or editing rules, contact points and dashboards,
paging and traces.

## The providers

| Provider | Plugin | What it serves | Setup |
|:--|:--|:--|:--|
| Grafana | `observability-grafana` | a Grafana stack (OSS, Enterprise or Cloud) with Grafana-managed alerting, Prometheus-type and Loki datasources | [Connect a Grafana stack](https://graal.systems/en/docs/agentic-platform/connectors/profiles/observability/observability-grafana) |

## Install the observability plugin and a provider

1. **Install `observability`** in your organisation, from the console's **Plugins** page. It brings the agent,
   the skill, the template and the evals. The installer plays the evals before it writes anything.
2. **Install a provider plugin**, `observability-grafana`. It requires `observability`: the installer refuses it
   while `observability` is not installed. It brings a server, so the install waits for a second
   administrator's approval in **Plugins**. The installer checks that the server serves the profile: every
   tool, the same access, a governance never weaker, compatible schemas.
3. **Configure its connector.** The install creates the server's default instance: a connector named after the
   server (`observability-grafana`), `unconfigured` until its form is filled. Follow the provider's setup page:
   what to create in Grafana, then what to type in the form. Secrets are sealed: typed once, never shown again.
4. **Create a project from the template** `plugin:observability/alert-triage`. A work item names the alert (the
   provider's setup page gives the trigger a webhook can call); the agent writes the triage, and the people of
   `on-call` decide a proposed silence in **Approvals**.

## Several stacks

- **Two Grafanas.** On **Library → Plugins**, the server's **Add instance** creates another connector of the
  same server, for example `observability-grafana-eu` (a name of 2 to 48 characters, lowercase letters, digits
  and dashes, unique among the organisation's connectors). It has its own configuration, sealed secrets,
  policies and egress. Configure it from the same setup page. The default instance cannot be deleted alone;
  uninstalling the plugin removes every instance.
- **Another stack.** A provider plugin for another stack installs beside `observability-grafana`. The agent
  names the profile `observability/observability@1`, not a connector: when a run starts, the platform opens
  every connector whose server implements the profile and that the project may use, each under its own name
  (`observability-grafana__list_firing_alerts`, …).
- **Which one acts.** The agent calls `get_provider` on every instance first, works on the one that fires the
  alert, and refuses to guess when several fire the same alert. Each call is governed as a call to that
  connector: its own operations, policies, approvals and ledger lines.
- **A limit.** One run opens at most 16 instances for one profile by default; the ones left out are named in the
  run.

## Go further

- [Profiles and providers](https://graal.systems/en/docs/agentic-platform/build/plugins#profiles-and-providers)
  and [Generic MCP servers](https://graal.systems/en/docs/agentic-platform/build/generic-mcp-servers), in the
  guide to building plugins.
- The profile itself, tool by tool:
  [`plugins/observability/profiles/observability.yaml`](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/observability/profiles/observability.yaml).
- To serve the profile for another stack, run the conformance suite against your server:
  [`plugins/observability/conformance`](https://github.com/graalsystems/tranibor-agents/tree/main/plugins/observability/conformance).
