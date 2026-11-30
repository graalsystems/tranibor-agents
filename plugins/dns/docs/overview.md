---
title: "DNS: the dns plugin and its providers"
sidebar_label: DNS
description: "The dns plugin: the dns/dns@1 profile, the dns-steward agent, its skill, the dns-change template and evals, the providers that serve it (OVHcloud, GoDaddy), and how to install them, one provider or several."
profile: dns/dns@1
provider_labels: "dns-ovh: OVHcloud; dns-godaddy: GoDaddy"
---

# DNS: the dns plugin and its providers

DNS changes for zones at any provider, planned by an agent and applied under a person's approval. The work is
split in two kinds of plugins:

- **`dns`, the profile plugin.** It declares the profile `dns/dns@1` (what any DNS server must serve) and carries
  everything that does not depend on the provider: the agent, its skill, the template and the evals. It runs no
  server and reaches no system on its own.
- **A provider plugin per DNS host**, such as `dns-ovh` or `dns-godaddy`. Each one runs one MCP server that
  implements `dns/dns@1` for one provider, and ships the setup page of its connector.

You install `dns` and at least one provider. The agent names the profile, never a provider, so the same agent
and the same template work with OVHcloud, GoDaddy, or both at once.

## What the dns plugin brings

| Part | Name | What it does |
|:--|:--|:--|
| Profile | `dns/dns@1` | 11 tools: reads (`get_provider`, `list_zones`, `get_zone`, `list_records`, `get_record`, `export_zone`), a plan that writes nothing (`plan_changes`), and the writes `create_record`, `update_record`, `delete_record` and `publish`, with their governance floor |
| Agent | `dns-steward` | reads a zone, plans the minimal change with TTL advice, finds dangling records, and proposes the writes as governed actions |
| Skill | `dns-change-hygiene` | TTL before a change, CNAME rules, dangling records, what a publish does |
| Template | `dns-change` | request, plan (the agent), review (the people of `zone-owners`), done |
| Evals | `evals/dns-steward.yaml` | instruction checks, and live cases on a provider's fake |
| Conformance suite | `conformance/` | the tests a provider's server runs against itself to prove it serves the profile |

The governance floor is the profile's, and a provider may raise it, never lower it: `delete_record` and
`publish` always wait for a person's approval, `create_record` is idempotent through the platform's
`action_key`, and `update_record` and `delete_record` return what undoes them. The profile leaves out zone
history and audit, DNSSEC, and NS and SOA changes.

## The providers

| Provider | Plugin | What it serves | Setup |
|:--|:--|:--|:--|
| OVHcloud | `dns-ovh` | zones hosted at OVHcloud (API v1, regions `ovh-eu`, `ovh-ca`, `ovh-us`), through a consumer key restricted to the listed zones | [Connect OVHcloud DNS zones](https://graal.systems/en/docs/agentic-platform/connectors/profiles/dns/dns-ovh) |
| GoDaddy | `dns-godaddy` | zones hosted at GoDaddy (Domains API v3), through a personal access token; the connector's `zones` list is the only restriction | [Connect GoDaddy DNS zones](https://graal.systems/en/docs/agentic-platform/connectors/profiles/dns/dns-godaddy) |

Each provider's server refuses a zone that is not in its `zones` list, even to read, before any call to the
provider.

## Install the dns plugin and a provider

1. **Install `dns`** in your organisation, from the console's **Plugins** page. It brings the agent, the skill,
   the template and the evals. The installer plays the evals before it writes anything.
2. **Install a provider plugin**, for example `dns-ovh`. It requires `dns`: the installer refuses it while `dns`
   is not installed. It brings a server, so the install waits for a second administrator's approval in
   **Plugins**. The installer checks that the server serves the profile: every tool, the same access, a
   governance never weaker, compatible schemas.
3. **Configure its connector.** The install creates the server's default instance: a connector named after the
   server (`dns-ovh`), `unconfigured` until its form is filled. Follow the provider's setup page: what to create
   at the provider, then what to type in the form. Secrets are sealed: typed once, never shown again.
4. **Create a project from the template** `plugin:dns/dns-change`. A work item names the zone and the change; the
   agent writes the plan, and the people of `zone-owners` decide each proposed write in **Approvals**.

## Several providers, several accounts

- **Two providers.** Install both provider plugins (`dns-ovh` and `dns-godaddy`), each configured on its own
  connector, with its own secrets and egress. The agent names the profile `dns/dns@1`, not a connector: when a run
  starts, the platform opens every connector whose server implements the profile and that the project may use,
  each under its own name (`dns-ovh__list_records`, `dns-godaddy__list_records`).
- **Two accounts at one provider.** On **Library → Plugins**, the server's **Add instance** creates another
  connector of the same server, for example `dns-ovh-customer-b` (a name of 2 to 48 characters, lowercase
  letters, digits and dashes, unique among the organisation's connectors). It has its own configuration, sealed
  secrets, policies and egress. Configure it from the same setup page. The default instance cannot be deleted
  alone; uninstalling the plugin removes every instance.
- **Which one acts.** The agent calls `get_provider` on every instance first, acts on the one that serves the
  zone, and refuses to guess when none or several do. Each call is governed as a call to that connector: its
  own operations, policies, approvals and ledger lines.
- **A limit.** One run opens at most 16 instances for one profile by default; the ones left out are named in the
  run.

## Go further

- [Profiles and providers](https://graal.systems/en/docs/agentic-platform/build/plugins#profiles-and-providers)
  and [Generic MCP servers](https://graal.systems/en/docs/agentic-platform/build/generic-mcp-servers), in the
  guide to building plugins.
- The profile itself, tool by tool:
  [`plugins/dns/profiles/dns.yaml`](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/dns/profiles/dns.yaml).
- To serve the profile for another provider, run the conformance suite against your server:
  [`plugins/dns/conformance`](https://github.com/graalsystems/tranibor-agents/tree/main/plugins/dns/conformance).
