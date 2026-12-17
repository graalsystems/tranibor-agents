# Tranibor agents

Agents for [Tranibor](https://github.com/graalsystems/tranibor), the open-source platform of governed agents,
each packaged as a **plugin** the platform installs by itself: ServiceNow triage, access requests, Microsoft 365,
SharePoint and Confluence search, DNS, identity, GitOps, vulnerability management, procurement, month-end close,
software delivery and more.

[![Licence: Apache 2.0](https://img.shields.io/badge/licence-Apache%202.0-blue.svg)](LICENSE)
[![CI](https://github.com/graalsystems/tranibor-agents/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/graalsystems/tranibor-agents/actions/workflows/ci.yml)

**[The plugins](#plugins)** · **[Installing](#installing)** · **[Your first plugin](#your-first-plugin)** ·
**[Tranibor](https://github.com/graalsystems/tranibor)** ·
**[Documentation](https://graal.systems/en/docs/agentic-platform)**

A plugin is one directory with a `plugin.yaml` at its root (`apiVersion: tranibor/v1`, `kind: Plugin`).
It carries what an agent needs to do its job:

| Part | What it is |
|:--|:--|
| `agents/` | the agents, in the catalogue entry shape (`catalogue:` + `agent:`) |
| `skills/` | `SKILL.md` directories the agents carry |
| `templates/` | project templates: workflows, routing, policy |
| `evals/` | evaluation cases run before a version is released, and cases of the core's eval matrix (`contents.matrix_cases`) |
| `procedures/` | step-by-step guides for whoever installs and configures it |
| `servers/` | when the agent needs code to reach a system: an MCP server image the platform runs and governs |
| `hosted/` | when the agent is a program rather than a prompt: its source, built into the image the platform runs ([example](plugins/vulnerability-coded)) |

The format is specified by ADR 0093 and ADR 0094 in the Tranibor repository, and checked by
`tranibor plugin validate`.

A plugin may also give the core's eval matrix its own cases: agent cases in the core's format, declared in
`contents.matrix_cases`, each played by the matrix in its cells against the plugin's server on its fake,
which the server's file declares (`fake: {env, scenes}`). In a scripted cell the core reaches the server
on a fake registered in its process; in a live cell, on an eval instance the platform runs with those
variables only. See [CONTRIBUTING.md](CONTRIBUTING.md#matrix-cases-and-a-servers-fake); `servicenow`
ships two (E3 and C1 of the tool-script matrix).

## Plugins

| Plugin | What it does |
|:--|:--|
| [`servicenow`](plugins/servicenow) | Triage ServiceNow incidents under human approval: the `itsm-triager` agent, an `itsm-incident-triage` template, the MCP server over the Table API (tracker included), the instance set-up procedure |
| [`access-requests`](plugins/access-requests) | The requests a technical lead or an IT desk receives all day, sorted by an agent that only reads: an access request opens one grant per directory group, each a governed `add_to_group` the tool's approvers group decides, never the person it grants nor who asked; a bug is filed in its solution's project, whatever its tracker, once the desk approves; anything else goes to a person. Fed by a trigger |
| [`microsoft-365`](plugins/microsoft-365) | Read Microsoft 365 as each person, with their delegated permissions only: calendar events, and the mail and Teams chats they share with another person, through one MCP server over Microsoft Graph; the Entra application procedure and its automated check |
| [`documents`](plugins/documents) | The profile `documents/documents@1` of live, permission-exact document search: find, read as text and list the places (sites, spaces) of what a person may see at a source, as that person, nothing indexed or stored by the provider; four reads and no write, with a conformance suite whose key check is that a person never gets another's private document; and the agent `documentalist`, which answers a question from the organisation's documents with a citation for every statement, from the knowledge bases of its run and from a live search at each source. It brings no server: a provider plugin does |
| [`documents-sharepoint`](plugins/documents-sharepoint) | SharePoint and OneDrive as each person, with their delegated permissions only (`Files.Read.All`, `Sites.Read.All`), through one MCP server over Microsoft Graph that implements `documents/documents@1`: search of every file type, listing of sites, and the text of Excel workbooks and, once the tenant's SharePoint and OneDrive hosts are set, of Word, PowerPoint, PDF (text layer, no OCR), text, Markdown, CSV and HTML files (the download goes to those hosts alone, without the person's token); legacy `.doc`/`.xls`/`.ppt` and other files are found but not read; the Entra application procedure; proved on its fake only, never against a real tenant |
| [`documents-confluence`](plugins/documents-confluence) | Confluence Cloud as each person, with their own Atlassian email and API token (the core's per-member secrets), through one MCP server over Confluence's REST APIs that implements `documents/documents@1`: search of pages and blog posts by words (the CQL is built from quoted words, never from what an agent typed), listing of spaces, and a page read as Markdown with absolute links; egress is the site's own host from the connector's `base_url`; the API-token procedure; proved on its fake only, never against a real site |
| [`microsoft-365-desk`](plugins/microsoft-365-desk) | An IT desk's requests as work items: a Microsoft 365 shared mailbox (Graph application permissions restricted to it by Exchange RBAC for Applications) and Teams channels through a bot whose deliveries are verified, as one MCP server that is a plugin tracker; the requester is answered in the original thread, once per governed action; the `access-requests-m365` template on that tracker; the Entra, Exchange, Azure Bot and Teams app procedure |
| [`pennylane`](plugins/pennylane) | Pennylane as the books of a company, read only, through one MCP server on Pennylane's API v2 that implements the `accounting/accounting@1` profile: customer invoices, money received, unreconciled bank movements, supplier invoices and suppliers, with a company token of five read scopes; no payment, no write, no IBAN or BIC in anything it returns |
| [`lucca`](plugins/lucca) | Lucca as the HR administration of a company, read only, through one MCP server on Lucca's public API that implements the `hr-admin/hr-admin@1` profile: absences, arrivals and departures, and the variable elements of pay, with an API key of the account; leave counters are not served (`not_supported`); no write, no salary, no bank or medical detail in anything it returns |
| [`boondmanager`](plugins/boondmanager) | BoondManager as a time and billing system and as the HR administration of a company, through one MCP server that implements two profiles, `time-billing/time-billing@1` (people, projects, orders, activity reports, invoices, absences and expense lines, through its REST API with each member's own token, with governed draft-invoice and expense-decision writes and a daily call ceiling) and `hr-admin/hr-admin@1` (read only: absences, arrivals and departures from the contracts' dates, and the advantages paid as pay variables, always through the REST API at one call per person; leave counters are not served (`not_supported`) and a pay variable's state is always `draft` because BoondManager has none); no write besides the governed ones, no salary, no bank or medical detail in anything it returns; proved on its simulator only, never against a real BoondManager |
| [`investment-research`](plugins/investment-research) | Research campaigns over listed products: the `investment-research` template (snapshot, profile and backtest jobs in the `investment-research` job image, a strategist and an analyst, one memo and a person's decision per relevant product) and the procedures of the `marketdata` connector types; the connectors themselves are the core's extension `tranibor-investment-research` |
| [`procurement`](plugins/procurement) | Compare supplier offers with every number computed by a job: the `procurement-sourcing` template (offers handed to a work item, read into a structure, compared and tiered in the `tranibor-procurement` job image, a memo that quotes only measured amounts, a buyer's or a committee's award). It brings no server, so it installs where no plugin server runs (the local `docker compose` install) |
| [`procurement-operations`](plugins/procurement-operations) | A purchasing department's governed writes, every one under a person's approval, over the `purchasing` MCP server (a fake backend and Odoo): the `procurement-operations` template (supplier onboarding approved by two people, purchase requests, contract renewal campaigns); the `purchasing-desk` assistant files a purchase request from a conversation. Needs a deployment that runs plugin servers; its version continues `procurement`'s numbering (0.3.0) |
| [`software-delivery`](plugins/software-delivery) | The 19 agents of a governed software delivery, from triage to the production go or no-go, with eleven skills (`madr-4`, `test-first`, `code-review`, …) and their evals |
| [`netops`](plugins/netops) | The `netops` agent: network diagnosis through the pfSense, Cilium and nginx connectors, every change proposed as code |
| [`authoring`](plugins/authoring) | The agents that draft an organisation's agents and distil its knowledge bases into skills |
| [`mcp-clients`](plugins/mcp-clients) | The external MCP clients: ChatGPT, Claude (claude.ai, Code, Desktop), Copilot in VS Code, Cursor |
| [`requests`](plugins/requests) | The agents of the core's `default-request` workflow, for requests from any trade with no repository: `brief-writer` writes the brief a person approves, `assistant` produces the deliverable a person accepts |
| [`data-compute`](plugins/data-compute) | Offload a long computation (minutes to hours) to a data platform: the `compute-offload` template (an agent sizes the run inside the request's budget and submits it, a `job` step waits for it with no model, an agent writes the report with the key figures and a link to the run, a person accepts; a failed run is triaged), the agents `data-compute` and `data-compute-analyst`, the evals. Reaches the platform through an organisation MCP connector named `compute`; a held approval is reported as held, never as a run. It brings no server |
| [`data-compute-lacydon`](plugins/data-compute-lacydon) | Lacydon, the open-source core of the graal Data Platform, as the `compute` connector of `data-compute`: the procedure for an OAuth client restricted to one project and the exact tools to open. It brings no server: Lacydon runs its own MCP server |
| [`sas-migration`](plugins/sas-migration) | Migrate a SAS estate to Python/PySpark program by program, with a proof of equivalence: an inventory opens one conversion per program, an agent converts it as a pull request, the platform runs the original and the conversion on the same inputs and its `compare` job measures the outputs, a person validates. The agents never declare an equivalence; the reference (graal-sas or the client's outputs) is a decision left to a person. Requires `software-delivery` and `data-compute` |
| [`month-end-close`](plugins/month-end-close) | Month-end reconciliation and close: a data platform job reconciles invoices, ledger entries and bank lines, a `job` step keeps the exceptions above a materiality threshold, each becomes a child work item for its owner (SLA, reminder, escalation to the close manager, an agent drafts the explanation), and a person accepts the close once every exception is answered. The platform computes, nothing is approved on it. Reaches it through the `compute` connector; it brings no server |
| [`personal-assistant`](plugins/personal-assistant) | What a person who installs Tranibor for themself starts with: the `personal-request` template (a brief they approve, a deliverable they accept) on the `requests` plugin's two agents, which it requires and names by reference. No server, no connector, no repository; every agent step on `claude-code`, the backend a run on the person's own subscription can use |
| [`vulnerability-coded`](plugins/vulnerability-coded) | The vulnerability triager as a program instead of a prompt, and the worked example of a **coded agent**: `vuln-triager-coded` (LangGraph, run as a hosted agent from its own signed image) has the inputs and outputs of `vuln-triager`; rules decide, and a model is asked one question only when they cannot tell. Read only. Requires `vulnerability`, and a deployment whose operator allows the image |

### Domain profiles and their providers

An IT domain is split in two (ADR 0224 in the Tranibor repository). A **profile plugin** declares the
domain's contract, a *profile* (`profiles/<domain>.yaml`: the tools, their access and their governance
floor), and carries the generic agents, skills, templates, evals and a conformance suite. A **provider
plugin** runs one MCP server that implements the profile for one product; the installer proves it does
(same tools, same access, governance never weaker, compatible schemas). An agent names the profile, not a
product: every instance the project may use serves it, so two providers (OVHcloud and GoDaddy), or two
sites of one, answer the same agent. Each instance is configured in the console from the server's schema,
secrets included. Each profile plugin's `docs/overview.md` is its page on the documentation site, above
its providers' setup pages.

| Profile | Agents | Providers |
|:--|:--|:--|
| [`dns`](plugins/dns) | `dns-steward`: reads zones, plans a change that writes nothing, applies it under approval, publishes | [`dns-ovh`](plugins/dns-ovh), [`dns-godaddy`](plugins/dns-godaddy) |
| [`identity`](plugins/identity) | `identity-steward` (dormant accounts, MFA, admins, group drift) and `joiner-leaver` (onboarding and offboarding, approved by the person's manager then IT) | [`identity-keycloak`](plugins/identity-keycloak) |
| [`lan`](plugins/lan) | `lan-steward`: a site's devices, clients, ports and networks; restarts and PoE power cycles under approval | [`lan-unifi`](plugins/lan-unifi) (local, or through Ubiquiti's cloud connector) |
| [`gitops`](plugins/gitops) | `gitops-steward`: why an application is out of sync or degraded, with its diff and history; sync, rollback and auto-sync pause under approval | [`gitops-argocd`](plugins/gitops-argocd) |
| [`observability`](plugins/observability) | `alert-triage`: groups firing alerts, finds the likely cause with queries as evidence, proposes a silence (approved) or an escalation | [`observability-grafana`](plugins/observability-grafana) |
| [`backup`](plugins/backup) | `backup-verifier`: every schedule has a recent good backup, locations are available; a restore test into an allowed target, under approval | [`backup-velero`](plugins/backup-velero) |
| [`certificates`](plugins/certificates) | `cert-watch` (read-only): what expires or is broken soon, and names issued that no inventory knows | [`certificates-probe`](plugins/certificates-probe), [`certificates-cert-manager`](plugins/certificates-cert-manager), [`certificates-ct`](plugins/certificates-ct) |
| [`documents`](plugins/documents) | `documentalist` (read-only): answers a question from the documents with the title, section and link behind every statement; indexed knowledge first, then a live search as the person; says what it could not find, read or reach | [`documents-sharepoint`](plugins/documents-sharepoint) (SharePoint and OneDrive, as each person), [`documents-confluence`](plugins/documents-confluence) (Confluence Cloud, as each person) |
| [`vulnerability`](plugins/vulnerability) | `vuln-triager`, `risk-assessor`, `remediation-planner`, `remediation-applier`, `vuln-verifier` and `posture-reporter`: a periodic posture, each finding triaged, scored deterministically, planned and fixed as code under a person's approval (or a runbook a person runs, or an exception its owner approves), proven gone by the detector's measure; three profiles (`inventory`, `exposure`, `advisories`), all read-only | [`vuln-advisories`](plugins/vuln-advisories) (advisories and the risk score), [`vuln-feed`](plugins/vuln-feed) (inventory and exposure from a detector's `vulnerability-feed/1` document) |

`software-delivery`, `netops`, `authoring` and `mcp-clients` are the core's built-in agent catalogue, moved here unchanged; see
[MIGRATION-FROM-CORE.md](MIGRATION-FROM-CORE.md).

## Installing

A Tranibor deployment reads plugins from **sources**. This repository is the source `tranibor`:

```yaml
plugins:
  sources:
    - name: tranibor
      index: oci://ghcr.io/graalsystems/tranibor-agents/index
      trust:
        issuer: https://token.actions.githubusercontent.com
        identity: https://github.com/graalsystems/tranibor-agents/.github/workflows/publish.yml@refs/heads/main
  defaultPlugins:
    - {source: tranibor, name: servicenow, version: "^0.1"}
```

Plugins listed in `defaultPlugins` are installed in every organisation at start-up; the others are
installed from the console (Catalogue → Plugins).

## Your first plugin

A plugin that carries an agent and its skills needs no server and no code: start from a small one.

1. Copy a plugin close to what you want as a model, for example [`requests`](plugins/requests) (agents and
   evals) or [`personal-assistant`](plugins/personal-assistant) (one template, no agent of its own), to
   `plugins/<your-name>/`.
2. In its `plugin.yaml`, set `metadata.name` to the directory's name, `metadata.version` to `0.1.0`, and
   describe it; then adapt `agents/`, `skills/`, `templates/` and `evals/` (the [layout](CONTRIBUTING.md#layout)).
3. From a checkout of [Tranibor](https://github.com/graalsystems/tranibor), check and pack it as CI does:

   ```bash
   uv run --package tranibor-cli tranibor plugin validate ../tranibor-agents/plugins/<your-name> --profiles-from ../tranibor-agents/plugins
   uv run --package tranibor-cli tranibor plugin pack ../tranibor-agents/plugins/<your-name> -o /tmp/<your-name>.tar.gz
   ```

4. Open a pull request, each commit signed off (`git commit -s`). [CONTRIBUTING.md](CONTRIBUTING.md) lists
   the rules and every check it runs.

## Publishing your own plugins

Nothing here is special to this repository. Any repository that publishes plugins as signed OCI
artifacts, with an `index.yaml`, is a source a deployment can add next to `tranibor`. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the layout and the checks.

## Licence

Apache License 2.0. Every commit certifies the [Developer Certificate of Origin](DCO).
