# social-bluesky plugin

The Bluesky provider of the `social/social@1` profile (plugin [`social`](../social)): an MCP server that publishes on
Bluesky as each member, with the handle and app password they type in My account, every publication and deletion under
a person's approval. It likes, replies, follows and sends nothing.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `social-bluesky` 0.1.0, requires `social`; core `>=0.33.4,<1.0.0` |
| Server | [`servers/social-bluesky.yaml`](servers/social-bluesky.yaml) | `implements: [social/social@1]`, two required member secrets (handle, app password), egress to the configured PDS only |
| Source | [`server/`](server) | the server, its fake Bluesky (`BLUESKY_FAKE=1`) and its tests |
| Procedure | [`procedures/connector.mcp.social-bluesky.md`](procedures/connector.mcp.social-bluesky.md) | the app password, the connector, why not OAuth |

What it proves: every tool of the profile on the fake network, the facets of links and hashtags in UTF-8 bytes, the
300-character count in graphemes, a replay finding its post through the record key derived from the action (after a
restart too), the session kept and opened again, an account's own password never sent. What it does not prove yet: a
run against Bluesky itself.

```sh
cd server && uv sync --dev && uv run pytest -q
```

## Against the real service

`server/tests/live/` publishes one post that says it is an automated check, replays it from a fresh process (the
record key derived from the action key must find it instead of writing a second post), reads it and deletes it.
Skipped without `TRANIBOR_LIVE_SOCIAL_BLUESKY_HANDLE` and `TRANIBOR_LIVE_SOCIAL_BLUESKY_APP_PASSWORD`; see its
docstring. It has not run against Bluesky yet: until it has, the replay is proved on the fake only.
