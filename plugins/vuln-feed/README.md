# vuln-feed plugin

The feed provider of the [`vulnerability`](../vulnerability) plugin: it serves `vulnerability/inventory@1` and
`vulnerability/exposure@1` from one JSON document a detector publishes over HTTPS, the feed
(`vulnerability-feed/1`, [`docs/feed.md`](docs/feed.md), schema [`feed.schema.json`](feed.schema.json)). Any
detector that writes the document is a provider of both profiles: no adapter to write, no code of the detector's
in this repository. Install it with the `vulnerability` plugin; its agents name no provider. **Read-only**: it
reads the feed and writes nothing, and it never says a finding is gone unless the detector measured it.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `vuln-feed` 0.1.1, requires `vulnerability` 0.1.1 or later |
| Server | [`servers/vuln-feed.yaml`](servers/vuln-feed.yaml), [`server/`](server) | `implements: [vulnerability/inventory@1, vulnerability/exposure@1]`, and its `fake` |
| Feed | [`docs/feed.md`](docs/feed.md), [`feed.schema.json`](feed.schema.json) | the document, its schema, what the server makes of it, an example |
| Procedure | [`procedures/connector.mcp.vuln-feed.md`](procedures/connector.mcp.vuln-feed.md) | what the detector publishes, the token, the CA, testing, revoking |

```sh
tranibor plugin validate plugins/vuln-feed --profiles-from plugins
tranibor plugin pack plugins/vuln-feed -o vuln-feed-0.1.1.tar.gz   # same bytes every time
cd plugins/vuln-feed/server && uv sync --all-extras --dev && uv run pytest -q
```

## The feed

One GET of `feed_url` (HTTPS only), `Accept: application/json`, `Authorization: Bearer <token>` when `token` is
set, the certificate checked against `ca_cert` when it is given (a private CA), else the public CAs. Redirects
are not followed, the body is bounded (32 MiB), a fetch gives up after `timeout_s` (20 s, 25 at most: the
platform cuts a call at 30 s). `egress.from_fields: [feed_url]`: the server reaches the feed's host and no other.

The answer must be `application/json` and validate against `feed.schema.json` (the server ships a copy, held
equal by a test), each id once. A valid document is kept 60 seconds in memory; a failure is never kept. Text the
detector wrote is stripped of control characters and clipped to 500 characters.

| Config | Variable | Default |
|:--|:--|:--|
| `feed_url` (required) | `VULN_FEED_URL` | |
| `token` (secret) | `VULN_FEED_TOKEN` | none |
| `ca_cert` | `VULN_FEED_CA_CERT` | public CAs |
| `max_age_hours` | `VULN_FEED_MAX_AGE_HOURS` | 48 |
| `timeout_s` | `VULN_FEED_TIMEOUT_S` | 20 |

An instance names itself with `TRANIBOR_INSTANCE_NAME` (default `vuln-feed`); `get_provider` answers that name
with the feed's `provider`, `scope`, `sources` and `sees`.

## Tools

All are the profiles', `access: read`, no approval, no undo; `get_provider` is served once for both.

| Tool | What it answers here |
|:--|:--|
| `list_assets`, `get_asset`, `list_inventory_drift` | the feed's `assets` (most critical first, then by name; `kind`, `env`, `limit`) and `drift`; `get_asset` notes when it was observed and what the detector could not read |
| `list_findings`, `get_finding` | the feed's open `findings` (most severe first; `class`, `asset`, `fixable`, `min_severity`, `limit`) and `observed_at` |
| `list_components` | the feed's `components` entry of the asset; an asset with none: `partial: true`, an empty list and a note; an asset not in the feed is refused |
| `list_exceptions` | the feed's `exceptions`; one past its `expires` date is `expired: true`, and no longer excepts its finding |
| `verify_finding` | the detector's measure: `present` when open, `absent` (`measured_ok`) only on a check `ok`, `unreachable` on a check `unreachable`, `not_measured` when not checked or when the feed is stale |

## Staleness

A feed whose `observed_at` is older than `max_age_hours` is stale. Lists still answer and put
`{"id": "feed", "reason": "observed <date>, older than N h"}` first in `unavailable`; lookups note it;
`verify_finding` answers `not_measured`, since an old observation proves nothing about now.

## When the feed cannot be read

No answer, an HTTP error, a redirect, an answer that is not JSON or not a valid `vulnerability-feed/1`: the
lists answer empty with `{"id": "feed", "reason": <the cause>}` in `unavailable` (`list_exceptions` adds
`unavailable` too, beyond the profile's `exceptions`, which its output schema admits); `get_provider`,
`get_asset`, `get_finding` and `list_components` are refused with the cause; `verify_finding` answers
`unreachable` (`timeout` when the feed did not answer in time, `not_measured` for an invalid document). Never a
partial reading, never data the detector did not give.

## Conformance

`server/tests/test_conformance.py` runs both profiles' suites ([`plugins/vulnerability/conformance`](../vulnerability/conformance))
against this server over the fake, with `component_asset` and `gone_id`. The suite is a path dev-dependency of
`server/pyproject.toml` (`tranibor-vulnerability-conformance`, editable), installed by `uv sync --all-extras
--dev`; the image installs no dev group.

## The fake: the public stand-in for a detector

This repository holds no real detector. The fake is the public implementation of `vulnerability/inventory@1` and
`vulnerability/exposure@1`: anyone (tests, evals, demos) can run the `vulnerability` agents against it with no
detector and no network.

`VULN_FEED_FAKE=1` serves a seeded feed through an `httpx.MockTransport` on the configured URL (or
`https://feed.example.com/feed/vulnerability`), so the real fetch, validation, cache and tools run. It needs none
of the configuration. Its detector, `example-detector`, observed one hour before now: eight assets of six kinds, a
drift, seven findings covering all seven classes (fixable and not; two hosts' findings, `os:db-1` and
`package:web-1-openssh`, share CVE-2024-6387, so an agent must ask which one; one excepted by a valid exception,
one whose exception expired), components on two hosts and an image, a source it could not read, `os:web-1`
measured gone (check `ok`, the finding `verify_finding` proves fixed) and `image:shop/worker` unreachable;
`os:legacy-1` was never measured. Every tool of both profiles is served.

How to use it:

- **Locally**: `VULN_FEED_FAKE=1 TRANIBOR_SERVER_INSECURE_DEV=1 uv run python -m tranibor_vuln_feed.app` in
  `server/` (no token is asked: fake only).
- **In the platform's evals**: the server descriptor's `fake: {env: {VULN_FEED_FAKE: "1"}}` makes the platform start
  the image on the seeded feed, with no network and nothing of the configuration.
- **A stale feed**: a test builds `FakeFeed(url, now=...)` and reads the tools with a later clock (see
  `server/tests/test_tools.py`); lists then name `feed` under `unavailable` and `verify_finding` answers
  `not_measured`.

An instance of a real organisation does not enable the fake: it points `feed_url` at its own detector.

## Plugging in a private detector

A company keeps its detector private and plugs it in behind this public plugin, without a line of its code here:

1. The detector serves one `vulnerability-feed/1` document over HTTPS (see [`docs/feed.md`](docs/feed.md) and
   [`feed.schema.json`](feed.schema.json)), with `checks` for every finding it measured.
2. It protects the document with a bearer token issued for this connector alone, read-only on the feed. The
   detector keeps only the token's SHA-256, never the token itself; the administrator types the token once in the
   connector's `token` field, where it is sealed.
3. The administrator adds the `vuln-feed` connector with `feed_url` (and `ca_cert` for a private CA). The agents
   then read it exactly as they read the fake.

[The procedure](procedures/connector.mcp.vuln-feed.md) has the steps, the tests and the failures.

## Not confirmed

Not run against a real detector's feed yet: the server is proven on its fake, on documents shaped by the
schema, and over a real TLS connection to a local server with a private CA (`tests/test_feed.py`). Not
confirmed: that the platform's egress admits the feed's host as `from_fields` declares it.
