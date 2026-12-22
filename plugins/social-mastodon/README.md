# social-mastodon plugin

The Mastodon provider of the `social/social@1` profile (plugin [`social`](../social)): an MCP server that publishes on
one Mastodon instance as each member, with the access token they type in My account, every publication and deletion
under a person's approval. It favourites, replies, boosts, follows and sends nothing.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `social-mastodon` 0.1.0, requires `social`; core `>=0.33.4,<1.0.0` |
| Server | [`servers/social-mastodon.yaml`](servers/social-mastodon.yaml) | `implements: [social/social@1]`, one required member secret (access token), egress to the configured instance only |
| Source | [`server/`](server) | the server, its fake instance (`MASTODON_FAKE=1`) and its tests |
| Procedure | [`procedures/connector.mcp.social-mastodon.md`](procedures/connector.mcp.social-mastodon.md) | the application and its three scopes, the connector, why not OAuth |

What it proves: every tool of the profile on the fake instance, the instance's own length with links counted as it
counts them, a replay answered by Mastodon's `Idempotency-Key` (after a restart too, within its hour) and by the
server's memory, the status's own text read back. What it does not prove yet: a run against a Mastodon instance.

```sh
cd server && uv sync --dev && uv run pytest -q
```

## Against the real service

`server/tests/live/` publishes one post that says it is an automated check, replays it from a fresh process (the
instance must honour `Idempotency-Key` and answer the first status), reads it and deletes every post it wrote.
Skipped without `TRANIBOR_LIVE_SOCIAL_MASTODON_INSTANCE_URL` and `TRANIBOR_LIVE_SOCIAL_MASTODON_TOKEN`; see its
docstring. It has not run against an instance yet: run it on each instance you use, compatible servers differ.
