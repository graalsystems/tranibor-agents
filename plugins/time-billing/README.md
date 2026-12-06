# time-billing plugin

The **profile** any time-and-billing system (a professional-services automation tool) serves to Tranibor agents (ADR 0224 in the Tranibor repository): `time-billing/time-billing@1`,
19 tools, three writes, each `human_approval: true` and idempotent through `action_key`: `create_invoice_draft`, `delete_invoice_draft`, `validate_expense_report`. This plugin runs no server and ships no agent yet: a provider plugin brings a server that
`implements: [time-billing/time-billing@1]`, and the agents that use the profile come with the first workflow that needs them.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `time-billing` 0.1.0, `contents.profiles`; core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/time-billing.yaml`](profiles/time-billing.yaml) | `time-billing/time-billing@1`: the tools, their schemas and the governance floor |
| Contract | [`PROFILE.md`](PROFILE.md) | the rules, the records, the errors, the compensations, what is left out and why, and a provider's obligations |
| Overview | [`docs/overview.md`](docs/overview.md) | the page of the documentation site (not packed) |
| Tests | [`tests/test_profile.py`](tests/test_profile.py) | the profile and its page agree; every write waits for a person and carries its key; no tool moves money and no field carries a bank detail |

**Status: version 1, draft**, open to change until it is frozen (PROFILE.md, "Status"). Its first provider is
[`boondmanager`](../boondmanager/README.md).
