# social plugin

The profile `social/social@1` of a social network an organisation publishes on: what any provider's MCP server must
serve. This plugin holds only the profile; a provider plugin brings the server that `implements: [social/social@1]`,
and the agents that use it come with the workflows that need them. The first provider is `social-linkedin`.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `social` 0.1.0, `contents.profiles`; core `>=0.33.4,<1.0.0` |
| Profile | [`profiles/social.yaml`](profiles/social.yaml) | `social/social@1`: 5 reads (authors, a post, its comments, its figures, the instance) and 2 writes (publish a post, and its compensation) |
| Contract | [`profiles/PROFILE.md`](profiles/PROFILE.md) | arguments, access, `human_approval` floor, compensation, idempotence key and typed errors of every tool |
| Overview | [`docs/overview.md`](docs/overview.md) | the page the documentation site shows above the providers' setup pages |

Every write waits for a person's approval. Nothing in the profile likes, follows, comments, reposts or sends a message.
