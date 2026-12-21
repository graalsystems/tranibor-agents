# purchases plugin

The profile `purchases/purchases@1`: what a server must serve so that a sync, typically a person's automation (core
ADR 0334), records the monthly card payments of a company's business cards as the payment of the month of each card's
yearly purchase ("achat"). This plugin holds only the profile; a provider plugin brings the server that
`implements: [purchases/purchases@1]` (today: `boondmanager`).

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `purchases` 0.1.0, `contents.profiles`; core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/purchases.yaml`](profiles/purchases.yaml) | `purchases/purchases@1`: `get_provider`, `get_purchase_settings`, `list_card_purchases` and the governed writes `open_card_purchase` and `record_card_month` |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | arguments, access, `human_approval` floor, idempotence by `action_key` and by a natural key (the title, the month's marker), outcomes and typed errors |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |

There is no bank detail and no card number anywhere in the profile, and nothing is paid: a payment's state is a label
a person reads. Why it is not `expenses/expenses@1`: an expense report belongs to a person and is submitted by them; a
purchase is the company's own commitment, settled month by month, and that is where the card statements go.
