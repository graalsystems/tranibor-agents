---
title: "GitOps: the gitops plugin and its providers"
sidebar_label: GitOps
description: "The gitops plugin: the gitops/gitops@1 profile, the gitops-steward agent, its skill, the gitops-change template and evals, the provider that serves it (Argo CD), and how to install them, one controller or several."
profile: gitops/gitops@1
provider_labels: "gitops-argocd: Argo CD"
---

# GitOps: the gitops plugin and its providers

Applications that a GitOps controller keeps equal to git, diagnosed by an agent when they drift, with syncs and
rollbacks under a person's approval. The work is split in two kinds of plugins:

- **`gitops`, the profile plugin.** It declares the profile `gitops/gitops@1` (what any GitOps server must
  serve) and carries everything that does not depend on the controller: the agent, its skill, the template and
  the evals. It runs no server and reaches no system on its own.
- **A provider plugin per controller**, today `gitops-argocd`. It runs one MCP server that implements
  `gitops/gitops@1` and ships the setup page of its connector.

You install `gitops` and a provider. The agent names the profile, never a controller.

## What the gitops plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `gitops/gitops@1` | 14 tools: reads (`get_provider`, applications, their resources, diff, events, sync windows, history, revision metadata), a plan that writes nothing (`plan_sync`), and the writes `refresh_application`, `sync_application`, `rollback_application` and `set_auto_sync`, with their governance floor |
| Agent | `gitops-steward` | says why an application is out of sync or degraded, with its diff and history, and proposes a sync, a rollback or an auto-sync pause |
| Skill | `gitops-troubleshooting` | drift or pending commit, partial sync, noise, hooks, what blocks a sync |
| Template | `gitops-change` | alert, diagnosis (the agent), review (the people of `platform-owners`), verification (the agent), done |
| Evals | `evals/gitops-steward.yaml` | instruction checks, and live cases on a provider's fake |
| Conformance suite | `conformance/` | the tests a provider's server runs against itself to prove it serves the profile |

The governance floor is the profile's, and a provider may raise it, never lower it: a sync, a rollback and a
change of auto-sync always wait for a person's approval; a refresh changes nothing that runs. The profile leaves
out creating, deleting or editing an application, projects and RBAC, and any change to git, which the agent
writes as text.

## The providers

| Provider | Plugin | What it serves | Setup |
|:--|:--|:--|:--|
| Argo CD | `gitops-argocd` | the Applications of the Argo CD projects that the connector's `projects` list allows | [Connect an Argo CD instance](https://graal.systems/en/docs/agentic-platform/connectors/profiles/gitops/gitops-argocd) |

## Install the gitops plugin and a provider

1. **Install `gitops`** in your organisation, from the console's **Plugins** page. It brings the agent, the
   skill, the template and the evals. The installer plays the evals before it writes anything.
2. **Install a provider plugin**, `gitops-argocd`. It requires `gitops`: the installer refuses it while `gitops`
   is not installed. It brings a server, so the install waits for a second administrator's approval in
   **Plugins**. The installer checks that the server serves the profile: every tool, the same access, a
   governance never weaker, compatible schemas.
3. **Configure its connector.** The install creates the server's default instance: a connector named after the
   server (`gitops-argocd`), `unconfigured` until its form is filled. Follow the provider's setup page: what to
   create in Argo CD, then what to type in the form. Secrets are sealed: typed once, never shown again.
4. **Create a project from the template** `plugin:gitops/gitops-change`. A work item names the application; the
   agent writes the diagnosis, and the people of `platform-owners` decide each proposed write in **Approvals**.

## Several controllers

- **Two Argo CDs.** On **Library → Plugins**, the server's **Add instance** creates another connector of the
  same server, for example `gitops-argocd-staging` (a name of 2 to 48 characters, lowercase letters, digits and
  dashes, unique among the organisation's connectors). It has its own configuration, sealed secrets, policies
  and egress. Configure it from the same setup page. The default instance cannot be deleted alone; uninstalling
  the plugin removes every instance.
- **Another controller.** A provider plugin for another controller installs beside `gitops-argocd`. The agent
  names the profile `gitops/gitops@1`, not a connector: when a run starts, the platform opens every connector
  whose server implements the profile and that the project may use, each under its own name
  (`gitops-argocd__get_application`, …).
- **Which one acts.** The agent calls `get_provider` on every instance first, acts on the one that serves the
  application, and refuses to guess when none or several do. Each call is governed as a call to that connector:
  its own operations, policies, approvals and ledger lines.
- **A limit.** One run opens at most 16 instances for one profile by default; the ones left out are named in the
  run.

## Go further

- [Profiles and providers](https://graal.systems/en/docs/agentic-platform/build/plugins#profiles-and-providers)
  and [Generic MCP servers](https://graal.systems/en/docs/agentic-platform/build/generic-mcp-servers), in the
  guide to building plugins.
- The profile itself, tool by tool:
  [`plugins/gitops/profiles/gitops.yaml`](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/gitops/profiles/gitops.yaml).
- To serve the profile for another controller, run the conformance suite against your server:
  [`plugins/gitops/conformance`](https://github.com/graalsystems/tranibor-agents/tree/main/plugins/gitops/conformance).
