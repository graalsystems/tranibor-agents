# social-instagram plugin

The Instagram provider of the `social/social@1` profile (plugin [`social`](../social)): an MCP server that publishes a
JPEG image, a carousel of 2 to 20 images, or an MP4 reel, as the professional account whose access token a member gave,
each under a person's approval. It likes, comments, follows and sends nothing.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `social-instagram` 0.1.0, requires `social`; core `>=0.34.11,<1.0.0` |
| Server | [`servers/social-instagram.yaml`](servers/social-instagram.yaml) | `implements: [social/social@1]`, each member's token, egress to `graph.instagram.com` and the media store only |
| Source | [`server/`](server) | the server, its fake Instagram and store (`INSTAGRAM_FAKE=1`) and its tests |
| Procedure | [`procedures/connector.mcp.social-instagram.md`](procedures/connector.mcp.social-instagram.md) | Meta's application, the token, the bucket, the connector |

**Why a bucket.** Instagram takes no file: it fetches each one at an address on the internet. The server puts the file in
the organisation's own private bucket under a random name, gives Instagram an address signed for one hour, and deletes the
file when the publication ends.

What it proves, on its fake network: an image, a carousel in its order and a reel; nothing public before the last step; a
replay after a lost answer publishes nothing more; no file left once a publication succeeded or was refused for good (one
Instagram is still reading waits for the next try); the signature, against the example AWS documents. What it does not prove yet: a run against Instagram itself, nor that
Instagram reads a signed address of a given store.

```sh
cd server && uv sync --dev && uv run pytest -q
```
