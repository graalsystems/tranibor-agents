# Tranibor agents

<p align="center">
  <strong>Ready-to-install agents for <a href="https://github.com/graalsystems/tranibor">Tranibor</a>.</strong><br>
  IT operations, software delivery, finance, HR, documents: each one a signed plugin the platform installs and governs.
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-16a34a?style=flat-square" alt="Apache 2.0"></a>
  <a href="#-the-catalogue"><img src="https://img.shields.io/badge/plugins-65-2563eb?style=flat-square" alt="65 plugins"></a>
  <a href="https://github.com/graalsystems/tranibor"><img src="https://img.shields.io/badge/for-Tranibor-111827?style=flat-square" alt="For Tranibor"></a>
  <img src="https://img.shields.io/badge/artifacts-signed%20OCI-0f766e?style=flat-square&logo=sigstore&logoColor=white" alt="Signed OCI artifacts">
  <img src="https://img.shields.io/badge/tools-MCP-7c3aed?style=flat-square" alt="MCP">
  <a href="DCO"><img src="https://img.shields.io/badge/commits-DCO-6b7280?style=flat-square" alt="DCO"></a>
</p>

<p align="center">
  <a href="#-install"><b>Install</b></a> ·
  <a href="#-the-catalogue"><b>Catalogue</b></a> ·
  <a href="#-whats-in-a-plugin"><b>What's in a plugin</b></a> ·
  <a href="#your-first-plugin"><b>Your first plugin</b></a> ·
  <a href="CONTRIBUTING.md"><b>Contributing</b></a> ·
  <a href="https://github.com/graalsystems/tranibor"><b>Tranibor</b></a>
</p>

---

Tranibor runs governed agents: workflows that agents and people carry forward under budgets, gates
and human approvals. **This repository holds the agents themselves.** Each one comes packaged as a
**plugin**: agents, skills, workflow templates, evals, setup procedures and, when an agent has to reach
a system, the MCP server that does it. A deployment installs plugins from this catalogue the way a
package manager installs packages.

## ✨ Why these agents

- **🛡️ Governed by default.** Every tool a server serves is declared with its access (`read` or
  `write`), and the platform refuses anything undeclared. A write that a customer or the public can see
  waits for a person's approval. Most agents here only read.
- **🔌 Capabilities, not products.** An agent names a *profile* (DNS, identity, backups, accounting…)
  instead of a vendor. OVHcloud and GoDaddy, or two sites of one, answer the same agent.
- **🧪 Runs without an account.** Every server has a fake mode, so its tests and the platform's demo
  need no real system. Where a plugin has been proved on its fake only, its row below says so (🧪).
- **📦 Signed and reproducible.** Plugins are published as signed OCI artifacts, packed
  reproducibly, validated by `tranibor plugin validate`, and each published version is immutable.
- **🧩 Open format.** Nothing here is special to this repository: any repository that publishes
  signed plugins with an index is a source a deployment can add.

## 🚀 Install

A Tranibor deployment reads plugins from **sources**. Add this repository as the source `tranibor`:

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
installed from the console (**Catalogue → Plugins**).

## 📚 The catalogue

Each row links to the plugin's own README, which says exactly what it serves, what it needs and what
has and has not been proved.

### 🛠️ IT operations

An IT domain is split in two ([ADR 0224](https://github.com/graalsystems/tranibor/blob/main/docs/adr/0224-a-plugin-server-implements-a-profile-a-plugin-declares-and-runs-as-named-instances.md)
in the Tranibor repository). A **profile plugin** declares the domain's contract (its tools, their
access and their governance floor) and carries the generic agents, skills, templates, evals and a
conformance suite. A **provider plugin** runs one MCP server that implements the profile for one
product; the installer proves it does (same tools, same access, governance never weaker, compatible
schemas). Each instance is configured in the console from the server's schema, secrets included.

```mermaid
flowchart LR
    A["🤖 Agent<br/>dns-steward"] -- "names the profile<br/>dns" --> P["📜 Profile plugin<br/>dns"]
    P --- O["🔌 dns-ovh"]
    P --- G["🔌 dns-godaddy"]
    O --> OVH["OVHcloud"]
    G --> GD["GoDaddy"]
```

| Profile | Agents | Providers |
| :-- | :-- | :-- |
| [`dns`](plugins/dns) | `dns-steward`: reads zones, plans a change that writes nothing, applies it under approval, publishes | [`dns-ovh`](plugins/dns-ovh), [`dns-godaddy`](plugins/dns-godaddy) |
| [`identity`](plugins/identity) | `identity-steward` (dormant accounts, MFA, admins, group drift) and `joiner-leaver` (onboarding and offboarding, approved by the person's manager then IT) | [`identity-keycloak`](plugins/identity-keycloak) |
| [`lan`](plugins/lan) | `lan-steward`: a site's devices, clients, ports and networks; restarts and PoE power cycles under approval | [`lan-unifi`](plugins/lan-unifi) (local, or through Ubiquiti's cloud connector) |
| [`gitops`](plugins/gitops) | `gitops-steward`: why an application is out of sync or degraded, with its diff and history; sync, rollback and auto-sync pause under approval | [`gitops-argocd`](plugins/gitops-argocd) |
| [`observability`](plugins/observability) | `alert-triage`: groups firing alerts, finds the likely cause with queries as evidence, proposes a silence (approved) or an escalation | [`observability-grafana`](plugins/observability-grafana) |
| [`backup`](plugins/backup) | `backup-verifier`: every schedule has a recent good backup, locations are available; a restore test into an allowed target, under approval | [`backup-velero`](plugins/backup-velero) |
| [`certificates`](plugins/certificates) | `cert-watch` (read-only): what expires or is broken soon, and names issued that no inventory knows | [`certificates-probe`](plugins/certificates-probe), [`certificates-cert-manager`](plugins/certificates-cert-manager), [`certificates-ct`](plugins/certificates-ct) |
| [`infrastructure`](plugins/infrastructure) | `infrastructure-guide` (read-only): what is there, whether it runs, what waits for care, what depends on what, and how old that observation is; a second profile describes routine maintenance under approval | none in this repository yet |
| [`vulnerability`](plugins/vulnerability) | six agents, from triage to proof of the fix: a periodic posture, each finding scored deterministically, planned and fixed as code under approval (or a runbook, or an exception its owner approves), proven gone by the detector's measure; read-only profiles | [`vuln-advisories`](plugins/vuln-advisories) (advisories and risk score), [`vuln-feed`](plugins/vuln-feed) (inventory and exposure from your detector's feed) |

| Plugin | What it does |
| :-- | :-- |
| [`vulnerability-coded`](plugins/vulnerability-coded) | The vulnerability triager as a **program** (LangGraph) instead of a prompt, run from its own signed image: rules decide, a model is asked only when they cannot tell. The worked example of a coded agent |
| [`netops`](plugins/netops) | Network diagnosis through the pfSense, Cilium and nginx connectors; every change proposed as code |
| [`servicenow`](plugins/servicenow) | Triage ServiceNow incidents under human approval: the `itsm-triager` agent, a template, an MCP server over the Table API (tracker included), the instance set-up procedure |
| [`trica`](plugins/trica) | The service desk of [trica](https://github.com/graalsystems/trica): an assistant that files a request the person confirms, and an agent that writes internal notes on purchases. It approves and sends nothing |

### 🙋 Requests and service desks

| Plugin | What it does |
| :-- | :-- |
| [`requests`](plugins/requests) | Requests from any trade, with no repository: `brief-writer` writes a brief a person approves, `assistant` produces the deliverable a person accepts |
| [`access-requests`](plugins/access-requests) | An IT desk's daily requests, sorted by an agent that only reads: each access grant is a governed write the tool's approvers decide (never the person it grants, nor who asked); bugs are filed in the right project |
| [`microsoft-365-desk`](plugins/microsoft-365-desk) | A shared mailbox and Teams channels as a tracker: requests become work items, and the requester is answered in the original thread |
| [`mailbox`](plugins/mailbox) | A mailbox at any provider by IMAP and SMTP, as one project's connector: requests read as plain text, one message with its file sent once by a governed action. It needs core 0.34.13 🧪 |
| [`field-desk`](plugins/field-desk) | A phone app for a small business that visits its customers: reminders, requests, dictated quotes and visits, each drafted by an agent and sent by a person. The reference app a partner copies. It needs core 0.34.13 🧪 |
| [`my-desk`](plugins/my-desk) | An app a member installs for themself: their next meetings prepared, and an answer drafted to each mail that expects one, with their own Microsoft 365 account. They read and change it, then press Send. It needs core 0.34.13 🧪 |
| [`personal-assistant`](plugins/personal-assistant) | What one person installing Tranibor for themself starts with: a brief they approve, a deliverable they accept. No server, no connector |

### 📄 Documents and collaboration

| Plugin | What it does |
| :-- | :-- |
| [`documents`](plugins/documents) | The profile of live, permission-exact document search, and the `documentalist` agent: answers from the organisation's documents with a citation for every statement. Its conformance suite checks that a person never gets another's private document |
| [`documents-sharepoint`](plugins/documents-sharepoint) | SharePoint and OneDrive as each person, with their delegated permissions only; reads Excel, Word, PowerPoint, PDF and more as text 🧪 |
| [`documents-confluence`](plugins/documents-confluence) | Confluence Cloud as each person, with their own credentials; pages read as Markdown 🧪 |
| [`microsoft-365`](plugins/microsoft-365) | Calendar, mail and Teams chats as each person, with their delegated permissions only, through Microsoft Graph |

| Profile | Providers |
| :-- | :-- |
| [`articles`](plugins/articles): an organisation's articles on a long-form platform; a draft, its publication and its withdrawal as governed writes, the original kept on the organisation's site | [`articles-devto`](plugins/articles-devto) 🧪 |
| [`social`](plugins/social): the authors a person may publish as, a post, its comments and its figures; a post published, or deleted, as a governed write; no like, follow, comment or message by an agent | [`social-linkedin`](plugins/social-linkedin) 🧪, [`social-bluesky`](plugins/social-bluesky) 🧪, [`social-mastodon`](plugins/social-mastodon) 🧪, [`social-x`](plugins/social-x) 🧪, [`social-instagram`](plugins/social-instagram) 🧪, [`social-youtube`](plugins/social-youtube) 🧪 |

### 💶 Finance, HR and purchasing

| Profile | Providers |
| :-- | :-- |
| [`crm`](plugins/crm): companies, contacts, opportunities, the history of activities; an activity logged as a governed write; a contact carries no phone or address | [`boondmanager`](plugins/boondmanager) 🧪 |
| [`accounting`](plugins/accounting): a company's books, read only (invoices, receipts, unreconciled bank movements, suppliers); no payment, no bank detail | [`pennylane`](plugins/pennylane) |
| [`hr-admin`](plugins/hr-admin): absences, arrivals and departures, pay variables, read only; no salary, no bank or medical detail | [`lucca`](plugins/lucca), [`boondmanager`](plugins/boondmanager) |
| [`time-billing`](plugins/time-billing): people, projects, orders, activity reports, invoices, expenses; draft invoices and expense decisions as governed writes | [`boondmanager`](plugins/boondmanager) 🧪 |
| [`expenses`](plugins/expenses): the expense types a person may use, and expense lines recorded into a person's monthly report under approval, each line once by its source id | [`boondmanager`](plugins/boondmanager) 🧪 |
| [`purchases`](plugins/purchases): the yearly purchase of each business card and its monthly payments; a year's purchase opened from last year's, and a month's card payments recorded on its payment (amounts, state, a recap document) under approval, each once | [`boondmanager`](plugins/boondmanager) 🧪 |

| Plugin | What it does |
| :-- | :-- |
| [`boondmanager`](plugins/boondmanager) | Beside the five profiles, BoondManager's records as each person, with their own token: search, read, create, change, delete, one by one or by lists of up to a hundred, decide on reports, attach files; every write approved on a card that shows what changes, sensitive data closed until opened 🧪 |
| [`month-end-close`](plugins/month-end-close) | A data platform job reconciles invoices, ledger and bank lines; each exception above a materiality threshold goes to its owner; a person accepts the close |
| [`procurement`](plugins/procurement) | Compare supplier offers without trusting a model with arithmetic: a job computes every number, the memo quotes only measured amounts, a buyer or a committee awards |
| [`procurement-operations`](plugins/procurement-operations) | A purchasing department's governed writes (supplier onboarding approved by two people, purchase requests, contract renewals), over a fake backend and Odoo |
| [`investment-research`](plugins/investment-research) | Research campaigns over listed products: snapshot, profile and backtest jobs, a strategist and an analyst, one memo and one human decision per product |

### 📊 Data and software

| Plugin | What it does |
| :-- | :-- |
| [`software-delivery`](plugins/software-delivery) | The 20 agents of a governed software delivery, from triage to the production go or no-go, with eleven skills (`madr-4`, `test-first`, `code-review`…) and their evals |
| [`data-compute`](plugins/data-compute) | Offload a long computation (minutes to hours) to a data platform: an agent sizes and submits it within budget, a step waits with no model, an agent reports, a person accepts |
| [`data-compute-lacydon`](plugins/data-compute-lacydon) | [Lacydon](https://github.com/graalsystems/lacydon), the open-source core of the graal Data Platform, as the `compute` connector of `data-compute` |
| [`sas-migration`](plugins/sas-migration) | Migrate a SAS estate to Python/PySpark program by program, with a proof of equivalence: the original and the conversion run on the same inputs, a job compares the outputs, a person validates |
| [`community-watch`](plugins/community-watch) | What the public says about a project, read only: Hacker News and GitHub mentions outside the organisation's own repositories, and the repositories' figures; an agent flags what needs a person's answer within 48 business hours and drafts it, never posting 🧪 |

### 🧱 Building blocks

| Plugin | What it does |
| :-- | :-- |
| [`authoring`](plugins/authoring) | The agents that draft an organisation's own agents and distil its knowledge bases into skills |
| [`mcp-clients`](plugins/mcp-clients) | The external MCP clients that reach Tranibor: ChatGPT, Claude (claude.ai, Code, Desktop), Copilot in VS Code, Cursor |

`software-delivery`, `netops`, `authoring` and `mcp-clients` are the core's built-in agent catalogue,
moved here unchanged; see [MIGRATION-FROM-CORE.md](MIGRATION-FROM-CORE.md).

## 📦 What's in a plugin

A plugin is one directory with a `plugin.yaml` at its root (`apiVersion: tranibor/v1`, `kind: Plugin`).
It carries what an agent needs to do its job:

| Part | What it is |
| :-- | :-- |
| `agents/` | the agents, in the catalogue entry shape (`catalogue:` + `agent:`) |
| `skills/` | `SKILL.md` directories the agents carry |
| `templates/` | project templates: workflows, routing, policy |
| `evals/` | evaluation cases run before a version is released, and cases of the core's eval matrix (`contents.matrix_cases`) |
| `procedures/` | step-by-step guides for whoever installs and configures it |
| `servers/` | when the agent needs code to reach a system: an MCP server image the platform runs and governs |
| `hosted/` | when the agent is a program rather than a prompt: its source, built into the image the platform runs ([example](plugins/vulnerability-coded)) |

The format is specified by [ADR 0093](https://github.com/graalsystems/tranibor/blob/main/docs/adr/0093-an-agent-ships-as-a-plugin.md) and [ADR 0094](https://github.com/graalsystems/tranibor/blob/main/docs/adr/0094-the-kernel-confines-the-agent-at-launch.md) in the Tranibor repository, and checked by
`tranibor plugin validate`.

<details>
<summary><b>Matrix cases and a server's fake</b></summary>

A plugin may also give the core's eval matrix its own cases: agent cases in the core's format, declared
in `contents.matrix_cases`, each played by the matrix in its cells against the plugin's server on its
fake, which the server's file declares (`fake: {env, scenes}`). In a scripted cell the core reaches the
server on a fake registered in its process; in a live cell, on an eval instance the platform runs with
those variables only. See [CONTRIBUTING.md](CONTRIBUTING.md#matrix-cases-and-a-servers-fake);
`servicenow` ships two (E3 and C1 of the tool-script matrix).

</details>

## 🤝 Publish your own, or contribute

Any repository that publishes plugins as signed OCI artifacts, with an `index.yaml`, is a source a
deployment can add next to `tranibor`. [CONTRIBUTING.md](CONTRIBUTING.md) gives the layout, the rules
and the checks every pull request runs: validation and a reproducible pack of each plugin, the tests of
each server and hosted agent, template tests against the core, gitleaks and the DCO.

### Your first plugin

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

4. Open a pull request, each commit signed off (`git commit -s`).

Questions, bug reports and requests for a new agent go in the
[issues](https://github.com/graalsystems/tranibor-agents/issues/new/choose); a vulnerability never does
([SECURITY.md](SECURITY.md)). Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## 📄 Licence

Apache License 2.0. Every commit certifies the [Developer Certificate of Origin](DCO).
