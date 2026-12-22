# articles-devto plugin

The dev.to provider of the `articles/articles@1` profile (plugin [`articles`](../articles)): an MCP server that writes
the organisation's articles on dev.to as its account, a draft first, then its publication, each under a person's
approval, with the original kept on the organisation's site (`canonical_url`). It comments, reacts and follows nothing.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `articles-devto` 0.1.0, requires `articles`; core `>=0.33.4,<1.0.0` |
| Server | [`servers/articles-devto.yaml`](servers/articles-devto.yaml) | `implements: [articles/articles@1]`, the API key as a sealed secret, egress to `dev.to` only |
| Source | [`server/`](server) | the server, its fake dev.to (`DEVTO_FAKE=1`) and its tests |
| Procedure | [`procedures/connector.mcp.articles-devto.md`](procedures/connector.mcp.articles-devto.md) | the organisation's account, its API key, the connector |

dev.to's API cannot delete an article, so a publication is undone by making it a draft again. What it proves: every tool
of the profile on the fake platform, the replay of a draft, the daily ceiling, the refusals before anything is sent.
What it does not prove yet: a run against dev.to itself.

```sh
cd server && uv sync --dev && uv run pytest -q
```

## Against the real service

`server/tests/live/` writes one unpublished draft with a fixed title and finds it again from a fresh process; it
never publishes. dev.to cannot delete through its API: remove the draft by hand afterwards. Skipped without
`TRANIBOR_LIVE_ARTICLES_DEVTO_API_KEY`; see its docstring. It has not run against dev.to yet.
