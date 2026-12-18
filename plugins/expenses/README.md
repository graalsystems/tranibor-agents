# expenses plugin

The profile `expenses/expenses@1`: what a server must serve so that a sync, typically a person's automation (core
ADR 0334), records expense lines into that person's monthly expense report. This plugin holds only the profile; a
provider plugin brings the server that `implements: [expenses/expenses@1]` (today: `boondmanager`).

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `expenses` 0.1.0, `contents.profiles`; core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/expenses.yaml`](profiles/expenses.yaml) | `expenses/expenses@1`: `get_provider`, `list_expense_types` and the governed write `record_card_expenses` |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | arguments, access, `human_approval` floor, idempotence by `action_key` and by each line's `source_id`, outcome per line and typed errors |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |

There is no bank detail and no card number anywhere in the profile. Why it is a profile of its own:
`time-billing/time-billing@1` is frozen, and recording lines is a write that profile does not have.
