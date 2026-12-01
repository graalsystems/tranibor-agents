---
title: "Identity: the identity plugin and its providers"
sidebar_label: Identity and access
description: "The identity plugin: the identity/identity@1 profile, the identity-steward and joiner-leaver agents, their skills, templates and evals, the provider that serves it (Keycloak), and how to install them, one directory or several."
profile: identity/identity@1
provider_labels: "identity-keycloak: Keycloak"
---

# Identity: the identity plugin and its providers

Access reviews, arrivals and departures in a directory of people, prepared by agents and decided by people. The
work is split in two kinds of plugins:

- **`identity`, the profile plugin.** It declares the profile `identity/identity@1` (what any identity server
  must serve) and carries everything that does not depend on the provider: the two agents, their skills, the
  templates and the evals. It runs no server and reaches no system on its own.
- **A provider plugin per directory product**, today `identity-keycloak`. It runs one MCP server that implements
  `identity/identity@1` and ships the setup page of its connector.

You install `identity` and a provider. The agents name the profile, never a product. A **directory** is a set of
people and their access (users, groups, sessions, credential state); at Keycloak it is a realm.

## What the identity plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `identity/identity@1` | 24 tools: reads (users, groups, sessions, privileged users, dormant users, users without a second factor, sign-in and admin events), plans that write nothing (`plan_joiner`, `plan_leaver`), and the writes `create_user`, `add_user_to_group`, `remove_user_from_group`, `disable_user`, `enable_user`, `logout_user` and `send_setup_email`, with their governance floor |
| Agent | `identity-steward` | audits dormant accounts, accounts without a second factor, administrators and group drift; proposes governed changes |
| Agent | `joiner-leaver` | turns an arrival or a departure into the ordered writes; refuses a request without an approver |
| Skills | `identity-review`, `jml-checklist`, `role-catalogue` | how to review access, the joiner and leaver checklist, a sample role catalogue to replace with yours |
| Templates | `identity-review`, `joiner-leaver` | an access review decided by the directory owners; an arrival or departure approved by the person's manager, then decided by IT |
| Evals | `evals/identity-steward.yaml`, `evals/joiner-leaver.yaml` | instruction checks, and live cases on a provider's fake |
| Conformance suite | `conformance/` | the tests a provider's server runs against itself to prove it serves the profile |

The governance floor is the profile's, and a provider may raise it, never lower it: creating a user, adding one
to a group, disabling, enabling, ending sessions and sending the setup mail always wait for a person's approval.
The profile leaves out deleting a user, passwords and credentials, impersonation, roles and realm or client
settings.

## The providers

| Provider | Plugin | What it serves | Setup |
|:--|:--|:--|:--|
| Keycloak | `identity-keycloak` | the realms of a Keycloak (Admin REST API) that the connector's `realms` list allows | [Connect Keycloak realms](https://graal.systems/en/docs/agentic-platform/connectors/profiles/identity/identity-keycloak) |

## Install the identity plugin and a provider

1. **Install `identity`** in your organisation, from the console's **Plugins** page. It brings the agents, the
   skills, the templates and the evals. The installer plays the evals before it writes anything.
2. **Install a provider plugin**, `identity-keycloak`. It requires `identity`: the installer refuses it while
   `identity` is not installed. It brings a server, so the install waits for a second administrator's approval
   in **Plugins**. The installer checks that the server serves the profile: every tool, the same access, a
   governance never weaker, compatible schemas.
3. **Configure its connector.** The install creates the server's default instance: a connector named after the
   server (`identity-keycloak`), `unconfigured` until its form is filled. Follow the provider's setup page: what
   to create in Keycloak, then what to type in the form. Secrets are sealed: typed once, never shown again.
4. **Create a project from a template**, `plugin:identity/identity-review` or `plugin:identity/joiner-leaver`.
   The agent writes the report or the plan, and people decide each proposed write in **Approvals**.

## Several directories, several providers

- **Two Keycloaks.** On **Library → Plugins**, the server's **Add instance** creates another connector of the
  same server, for example `identity-keycloak-partners` (a name of 2 to 48 characters, lowercase letters, digits
  and dashes, unique among the organisation's connectors). It has its own configuration, sealed secrets,
  policies and egress. Configure it from the same setup page. The default instance cannot be deleted alone;
  uninstalling the plugin removes every instance.
- **Another product.** A provider plugin for another directory installs beside `identity-keycloak`. The agents
  name the profile `identity/identity@1`, not a connector: when a run starts, the platform opens every connector
  whose server implements the profile and that the project may use, each under its own name
  (`identity-keycloak__find_users`, …).
- **Which one acts.** The agents call `get_provider` on every instance first and act on the one that serves the
  directory. Each call is governed as a call to that connector: its own operations, policies, approvals and
  ledger lines.
- **A limit.** One run opens at most 16 instances for one profile by default; the ones left out are named in the
  run.

## Go further

- [Profiles and providers](https://graal.systems/en/docs/agentic-platform/build/plugins#profiles-and-providers)
  and [Generic MCP servers](https://graal.systems/en/docs/agentic-platform/build/generic-mcp-servers), in the
  guide to building plugins.
- The profile itself, tool by tool:
  [`plugins/identity/profiles/identity.yaml`](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/identity/profiles/identity.yaml).
- To serve the profile for another directory, run the conformance suite against your server:
  [`plugins/identity/conformance`](https://github.com/graalsystems/tranibor-agents/tree/main/plugins/identity/conformance).
