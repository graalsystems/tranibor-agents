# time-billing plugin

The profile `time-billing/time-billing@1` of a services company's time and billing system: what any provider's MCP server must serve, version 0 of the back-office
connectors. This plugin holds only the profile; a provider plugin brings the server that `implements:
[time-billing/time-billing@1]`, and the agents that use it come with the workflows that need them. The first provider is `boondmanager`.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `time-billing` 0.1.0, `contents.profiles`; core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/time-billing.yaml`](profiles/time-billing.yaml) | `time-billing/time-billing@1`: 14 reads (people, projects, orders and what remains, monthly activity reports, deliveries, invoices, absences, expense lines) and 5 governed writes (a draft invoice and its discard, the validation or rejection of an expense line and its reopening) |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | arguments, access, `human_approval` floor, compensation, idempotence key and typed errors of every tool, and what v0 does not prove |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |

Every write is under `human_approval`; no operation issues or sends an invoice. The profile is a contract; **it has not been run against any real system**.
