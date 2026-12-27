# infrastructure plugin

Ask about the infrastructure in place: what is there, whether it runs, what waits for care, what depends on
what. This plugin holds what does not depend on the source: the **profiles** a server may serve, the agent, its
evals and the conformance suites. A provider plugin brings the server; this repository has none yet.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `infrastructure` 0.1.0, core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/overview.yaml`](profiles/overview.yaml) | `infrastructure/overview@1`: 5 tools, read-only |
| Profile | [`profiles/maintenance.yaml`](profiles/maintenance.yaml) | `infrastructure/maintenance@1`: 4 tools, one write under approval |
| Agent | [`agents/infrastructure-guide.yaml`](agents/infrastructure-guide.yaml) | the overview tools and the maintenance reads; is not given `start_maintenance` |
| Evals | [`evals/infrastructure-guide.yaml`](evals/infrastructure-guide.yaml) | instruction checks, and live cases for a provider's fake |
| Conformance | [`conformance/`](conformance) | one pytest suite per profile, run against a server's fake |

## The profiles

A server implements `overview`, `maintenance` or both. With no maintenance server, the agent says that no
maintenance source is connected.

| Profile | Tool | Access | Governance floor |
|:--|:--|:--|:--|
| `overview` | `get_provider`, `get_info`, `get_status`, `find_assets`, `describe_asset` | read | none |
| `maintenance` | `get_provider`, `plan_maintenance`, `get_maintenance` | read | none |
| `maintenance` | `start_maintenance` | write | `human_approval`, `action_key` |

`health` says whether something runs. What is overdue for care (updates, vulnerabilities, versions out of
support, drift) is counted apart as `upkeep` and never makes a thing `degraded`.

The server decides what each caller may use, and says so in `get_provider`. A tool the caller may not use
answers `not_allowed`; one the source cannot serve, `not_supported`. Maintenance is a closed list of actions
(`install_security_updates`, `restart_hosts`), never a command: a workflow step starts it under a person's
approval. This plugin ships no such workflow.

Left out on purpose: commands, configuration changes, adding or retiring assets, and cancelling a maintenance.
