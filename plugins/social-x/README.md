# social-x plugin

The X (formerly Twitter) provider of the `social/social@1` profile (plugin [`social`](../social)): an MCP server that
publishes on X as each person with their own consent, every publication and deletion under a person's approval. It
likes, replies, reposts, follows and sends nothing.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `social-x` 0.1.0, requires `social`; core `>=0.34.3,<1.0.0` |
| Server | [`servers/social-x.yaml`](servers/social-x.yaml) | `implements: [social/social@1]`, `user_consent` only, egress to `api.x.com` only |
| Source | [`server/`](server) | the server, its fake X (`X_FAKE=1`) and its tests |
| Procedure | [`procedures/connector.mcp.social-x.md`](procedures/connector.mcp.social-x.md) | the X developer account, the app, the credits, the connector |

**It is proven on its fake X only.** No call has reached X itself: the server, its fake and the procedure are written
from X's documentation as of December 2026.

- **Proven on the fake**: every tool of the profile; the weighted length, on cases of X's own conformance suite; a
  post read back as it was written (`t.co` links, HTML entities, long posts); a replay, in the same process, after a
  restart, and after an answer that was lost; the daily ceiling; the refusal without a person's token.
- **Not proven**: the sign-in with a real X app and its token renewal, the time a new post takes to show on the
  account's timeline, and whether X honours `Idempotency-Key` for a given app (X calls it best-effort).

## What an administrator creates at X, and what it costs

- **A developer account and an app of type Native App** at <https://console.x.com>
  ([getting access](https://docs.x.com/x-api/getting-started/getting-access),
  [apps](https://docs.x.com/fundamentals/developer-apps)). A Native App is a public client: PKCE, no client secret. The
  confidential types (Web App, Automated App) do not work here, because X takes their secret in an HTTP Basic header
  only ([token request](https://docs.x.com/fundamentals/authentication/oauth-2-0/user-access-token)) and the platform
  sends one in the form's body.
- **Credits, bought in advance**: X bills each call, with no subscription
  ([pricing](https://docs.x.com/x-api/getting-started/pricing)). In December 2026: 0.015 USD to create a post,
  **0.200 USD when it holds a link**, 0.010 USD to delete one, 0.005 USD for a post read and 0.010 USD for a user read
  (less for what belongs to the app's owner). A publication also reads the account and its posts of the last 24 hours,
  to find a post already published.

## How a second publication is prevented

The server remembers each `action_key` while it runs, looks for the same text among the account's posts of the last
24 hours before sending anything (no answer: nothing is sent), and sends X an `Idempotency-Key`. When X's answer is
lost, it looks at the account again; when the post does not show yet, a replay sends nothing for two minutes, then
looks once more. What is left: a post X published and still does not show after those two minutes, on an app for
which X ignores `Idempotency-Key`.

```sh
cd server && uv sync --dev && uv run pytest -q
```

## Against the real service

`server/tests/live/` reads whose account it is with `TRANIBOR_LIVE_SOCIAL_X_TOKEN`. It writes only with
`TRANIBOR_LIVE_SOCIAL_X_WRITE=1`: one post, replayed (from a fresh process too), read back, then deleted. X bills these
calls. See its docstring. It has not run against X yet.
