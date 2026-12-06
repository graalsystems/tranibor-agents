# hr-admin plugin

The **profile** any HR administration system (an HRIS) serves to Tranibor agents (ADR 0224 in the Tranibor repository): `hr-admin/hr-admin@1`,
6 tools, reads only, minimised: no pay, no bank detail, no identification number, no reason for a leave. This plugin runs no server and ships no agent yet: a provider plugin brings a server that
`implements: [hr-admin/hr-admin@1]`, and the agents that use the profile come with the first workflow that needs them.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `hr-admin` 0.1.0, `contents.profiles`; core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/hr-admin.yaml`](profiles/hr-admin.yaml) | `hr-admin/hr-admin@1`: the tools, their schemas and the governance floor |
| Contract | [`PROFILE.md`](PROFILE.md) | the rules, the records, the errors, the compensations, what is left out and why, and a provider's obligations |
| Overview | [`docs/overview.md`](docs/overview.md) | the page of the documentation site (not packed) |
| Tests | [`tests/test_profile.py`](tests/test_profile.py) | the profile and its page agree; every write waits for a person and carries its key; no tool moves money and no field carries a bank detail |

**Status: version 1, draft**, open to change until it is frozen (PROFILE.md, "Status"). Its first provider is
[`lucca`](../lucca/README.md), which answers `not_supported` for `list_leave_balances`.
