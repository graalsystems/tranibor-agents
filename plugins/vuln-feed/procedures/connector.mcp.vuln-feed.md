---
id: connector.mcp.vuln-feed
title: Connect a detector's vulnerability feed
applies_to: {connector: mcp/vuln-feed}
audience: org_admin
version: 1
reviewed: 2026-12-06
vendor_docs:
  - {title: "The vulnerability-feed/1 document", url: "https://github.com/graalsystems/tranibor-agents/blob/main/plugins/vuln-feed/docs/feed.md"}
  - {title: "Its JSON schema", url: "https://github.com/graalsystems/tranibor-agents/blob/main/plugins/vuln-feed/feed.schema.json"}
  - {title: "The vulnerability profiles", url: "https://github.com/graalsystems/tranibor-agents/tree/main/plugins/vulnerability/profiles"}
egress: ["<feed host>"]
fields:
  feed_url: "https://detector.example.com/feed/vulnerability, the HTTPS address of the detector's feed"
  token: "optional: the bearer token the feed asks for, issued for this connector alone, typed once"
  ca_cert: "optional: the PEM of the CA that signs the feed's certificate, when it is not a public one"
  max_age_hours: "how old an observation may be before the feed is stale (48 by default)"
  timeout_s: "how long one fetch may take, in seconds (20 by default, 25 at most)"
---

## Before you start

This is the **feed provider** of the `vulnerability` plugin: its server, `vuln-feed`, implements the profiles
`vulnerability/inventory@1` and `vulnerability/exposure@1` by reading one JSON document your detector publishes
over HTTPS, the feed (`vulnerability-feed/1`). The agents and the `vuln-management` template come with
`vulnerability`, name the profiles and never the provider. Install both plugins in your organisation (Catalogue,
**Plugins**): `vulnerability` first, then `vuln-feed`, which requires it.

- The `vulnerability` and `vuln-feed` plugins installed in your organisation. The server runs in the platform;
  there is nothing to host on Tranibor's side. A plugin that brings a server waits for a second administrator's
  approval. For the risk scores, install `vuln-advisories` as well (`vulnerability/advisories@1`).
- A detector that publishes the feed: your own monitoring, a scanner's export, an inventory, anything that can
  write the document described in [the feed's page](https://github.com/graalsystems/tranibor-agents/blob/main/plugins/vuln-feed/docs/feed.md)
  and serve it at one HTTPS address reachable from the platform. The server reaches that host and no other.
- The server reads the feed and writes nothing, on the detector or anywhere else. It never says a finding is
  gone unless the detector's last observation checked it (`checks` status `ok`).

## At the detector

1. Publish the feed at one HTTPS address, `Content-Type: application/json`, with every field the schema
   requires (empty lists included: an omitted list is refused, never read as "nothing"). Validate it against
   `feed.schema.json` in the detector's own tests.
2. List in `checks` every finding id the observation measured, with `ok`, `finding` or `unreachable`. That list
   is what lets `verify_finding` prove a fix: a finding that is not in it is answered `not_measured`.
3. Protect it with a bearer token issued for this connector alone, read-only on the feed, and give it to the
   administrator who configures the connector; the detector keeps only its SHA-256. A feed on a private CA: export the CA's certificate (PEM).

## Permissions

| What | Where | Why |
|:--|:--|:--|
| HTTPS GET of the feed, at most once a minute per server process | the host of `feed_url` | everything the tools answer |
| nothing else | | no write, no other host, no redirect followed |

## In Tranibor

Open **Connectors**, add the plugin's `vuln-feed` connector. Paste the feed's address in `feed_url`, the token in
`token` if the feed asks for one, the CA's PEM in `ca_cert` if its certificate is a private CA's. Set
`max_age_hours` to about twice your detector's period (48 for a daily detector). Save. Several detectors: add one
connector per feed, each with its own name; the agents read them side by side.

## Test it

1. Press **Test** on the connector, then ask an agent of the `vulnerability` plugin for `get_provider`: it names
   the detector, its scope and its sources, as the feed says them.
2. `list_findings`: the open findings, most severe first, and `observed_at`. An entry `feed` under `unavailable`
   means the feed could not be read, or is stale; the reason says which.
3. `verify_finding` on a finding your detector fixed and checked since: `absent: true`, `reason: measured_ok`.
   On a finding it did not check: `not_measured`.

## When it fails

| You see | What it means | What to do |
|:--|:--|:--|
| `feed` under `unavailable`, `HTTP 401` or `HTTP 403` | the token is missing, wrong or revoked | issue a new token at the detector and type it again |
| `feed`: `no answer (ConnectError ...)` or `no answer within 20 s` | the platform cannot reach the feed | check the address and the cluster's egress to the feed's host |
| `feed`: `... CERTIFICATE_VERIFY_FAILED ...` | the feed's certificate is a private CA's | paste the CA's PEM in `ca_cert` |
| `feed`: `not a valid vulnerability-feed/1 document: <where>: ...` | the detector published a document the schema refuses | fix the detector's output at the place named; nothing of it is used until then |
| `feed`: `observed <date>, older than 48 h` | the detector has not observed since | check the detector's schedule; `verify_finding` answers `not_measured` meanwhile |
| `feed`: `redirected (HTTP 302), not followed` | the address answers with a redirect | type the final address |

To revoke, delete the connector, and revoke the token at the detector.
