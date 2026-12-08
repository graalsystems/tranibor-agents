# accounting plugin

The profile `accounting/accounting@1` of a company's books: what any provider's MCP server must serve, version 0 of the back-office
connectors. This plugin holds only the profile; a provider plugin brings the server that `implements:
[accounting/accounting@1]`, and the agents that use it come with the workflows that need them. No provider exists yet.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `accounting` 0.1.0, `contents.profiles`; core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/accounting.yaml`](profiles/accounting.yaml) | `accounting/accounting@1`: 9 reads (customer invoices, receipts, unreconciled bank movements, supplier invoices, suppliers) and no write |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | arguments, access, `human_approval` floor, compensation, idempotence key and typed errors of every tool, and what v0 does not prove |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |

There is no payment operation and no bank detail, anywhere in the profile. The profile is a contract; **it has not been run against any real system**.
