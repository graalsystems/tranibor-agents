# social-linkedin plugin

The LinkedIn provider of the `social/social@1` profile (plugin [`social`](../social)): an MCP server that publishes on
LinkedIn as each person with their own consent, as themselves or as a page they administer, every publication and
deletion under a person's approval. Beside the profile's operations, `publish_media_post` publishes images, a PDF
shown as a carousel, or an MP4 video that a step of the workflow made. It likes, comments, follows and sends nothing.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `social-linkedin` 0.3.0, requires `social`; core `>=0.34.9,<1.0.0` |
| Server | [`servers/social-linkedin.yaml`](servers/social-linkedin.yaml) | `implements: [social/social@1]`, `user_consent` only, egress to `api.linkedin.com` and `www.linkedin.com` only |
| Source | [`server/`](server) | the server, its fake LinkedIn (`LINKEDIN_FAKE=1`) and its tests |
| Procedure | [`procedures/connector.mcp.social-linkedin.md`](procedures/connector.mcp.social-linkedin.md) | the LinkedIn application, the Community Management API product, the connector |

What it proves: every tool of the profile on the fake network, the escaping of LinkedIn's little text, the replay of a
publication, the daily ceiling, the refusal without a person's token, and a person's post with an ordinary application
(the two self-serve products), files included: sent whole, in their order, refused before anything is published when
LinkedIn could not take them. What it does not prove yet: a run against LinkedIn itself.

```sh
cd server && uv sync --dev && uv run pytest -q
```

## Against the real service

`server/tests/live/` reads the member and the pages they administer with `TRANIBOR_LIVE_SOCIAL_LINKEDIN_TOKEN`.
It writes only when `TRANIBOR_LIVE_SOCIAL_LINKEDIN_WRITE_AUTHOR` names an author: one post, replayed (from a fresh
process for a page), read back for a page, then deleted. See its docstring. It has not run against LinkedIn yet.
