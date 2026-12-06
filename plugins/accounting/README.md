# accounting plugin

The **profile** any accounting system serves to Tranibor agents (ADR 0224 in the Tranibor repository): `accounting/accounting@1`,
9 tools, reads only: nothing is paid, approved for payment, reconciled or written. This plugin runs no server and ships no agent yet: a provider plugin brings a server that
`implements: [accounting/accounting@1]`, and the agents that use the profile come with the first workflow that needs them.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `accounting` 0.1.0, `contents.profiles`; core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/accounting.yaml`](profiles/accounting.yaml) | `accounting/accounting@1`: the tools, their schemas and the governance floor |
| Contract | [`PROFILE.md`](PROFILE.md) | the rules, the records, the errors, the compensations, what is left out and why, and a provider's obligations |
| Overview | [`docs/overview.md`](docs/overview.md) | the page of the documentation site (not packed) |
| Tests | [`tests/test_profile.py`](tests/test_profile.py) | the profile and its page agree; every write waits for a person and carries its key; no tool moves money and no field carries a bank detail |

**Status: version 1, draft**, open to change until it is frozen (PROFILE.md, "Status"). Its first provider is
[`pennylane`](../pennylane/README.md).
