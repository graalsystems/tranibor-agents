# social-youtube plugin

The YouTube provider of the `social/social@1` profile (plugin [`social`](../social)): an MCP server that publishes an MP4
video on a channel of the person who connected their Google account, and deletes it, each under a person's approval. It
likes, comments, subscribes and sends nothing.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `social-youtube` 0.1.0, requires `social`; core `>=0.34.11,<1.0.0` |
| Server | [`servers/social-youtube.yaml`](servers/social-youtube.yaml) | `implements: [social/social@1]`, `user_consent` only, egress to `www.googleapis.com` and `youtube.googleapis.com` only |
| Source | [`server/`](server) | the server, its fake YouTube (`YOUTUBE_FAKE=1`) and its tests |
| Procedure | [`procedures/connector.mcp.social-youtube.md`](procedures/connector.mcp.social-youtube.md) | the Google application, the connector |

What it proves, on its fake network: a video sent whole, once, even when YouTube's answer is lost midway; a replay that
publishes nothing, after a restart too; a video YouTube cannot read taken away; the privacy YouTube really gave. What it
does not prove yet: a run against YouTube itself. It sets no thumbnail and no subtitles.

```sh
cd server && uv sync --dev && uv run pytest -q
```

## Against the real service

`server/tests/live/` reads the channels with `TRANIBOR_LIVE_SOCIAL_YOUTUBE_TOKEN`. It writes only when
`TRANIBOR_LIVE_SOCIAL_YOUTUBE_WRITE_VIDEO` names an MP4: one private video, replayed, read back, then deleted.
