# articles plugin

The profile `articles/articles@1` of a long-form publishing platform an organisation writes on: what any provider's MCP
server must serve. This plugin holds only the profile; a provider plugin brings the server that
`implements: [articles/articles@1]`, and the agents that use it come with the workflows that need them. The first
provider is `articles-devto`.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `articles` 0.1.0, `contents.profiles`; core `>=0.33.4,<1.0.0` |
| Profile | [`profiles/articles.yaml`](profiles/articles.yaml) | `articles/articles@1`: 4 reads (articles, one article, its figures, the instance) and 3 writes (a draft, its publication, its withdrawal) |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | arguments, access, `human_approval` floor, compensation, idempotence key and typed errors of every tool |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |

Every write waits for a person's approval. Medium has no API to write, so it is no provider.
