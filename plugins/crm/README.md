# crm plugin

The profile `crm/crm@1` of a services company's CRM: what any provider's MCP server must serve. This plugin holds only
the profile; a provider plugin brings the server that `implements: [crm/crm@1]`, and the agents that use it come with
the workflows that need them. The first provider is `boondmanager`.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `crm` 0.1.1, `contents.profiles`; core `>=0.30.0,<1.0.0` |
| Profile | [`profiles/crm.yaml`](profiles/crm.yaml) | `crm/crm@1`: 9 reads (companies, contacts, opportunities, activities and their kinds) and 2 writes (log an activity, and its compensation) |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | arguments, access, `human_approval` floor, compensation, idempotence key and typed errors of every tool |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |

A contact carries a name, a job title, a department and a work e-mail, and nothing else about the person: no phone, no
address, no social network. There is no bank detail anywhere in the profile.
