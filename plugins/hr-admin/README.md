# hr-admin plugin

The profile `hr-admin/hr-admin@1` of a company's HR administration system: what any provider's MCP server must serve, version 0 of the back-office
connectors. This plugin holds only the profile; a provider plugin brings the server that `implements:
[hr-admin/hr-admin@1]`, and the agents that use it come with the workflows that need them. No provider exists yet.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `hr-admin` 0.1.0, `contents.profiles`; core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/hr-admin.yaml`](profiles/hr-admin.yaml) | `hr-admin/hr-admin@1`: 5 reads (absences, leave counters, arrivals and departures, the variable elements of pay) and no write |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | arguments, access, `human_approval` floor, compensation, idempotence key and typed errors of every tool, and what v0 does not prove |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |

There is no salary, bank detail or medical detail anywhere in the profile. The profile is a contract; **it has not been run against any real system**.
