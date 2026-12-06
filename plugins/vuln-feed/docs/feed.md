# The vulnerability feed, `vulnerability-feed/1`

One JSON document a detector publishes over HTTPS, and the only thing the [`vuln-feed`](../README.md) server
reads: what the detector observed last, shaped as the `vulnerability` plugin's profiles
[`inventory@1`](../../vulnerability/profiles/inventory.yaml) and [`exposure@1`](../../vulnerability/profiles/exposure.yaml)
shape it. Any detector can publish it: an infrastructure team's monitoring, a scanner's export, a registry's
scans merged with an inventory. The JSON schema is [`feed.schema.json`](../feed.schema.json); validate the
document against it in the detector's own tests.

## The request

`GET <feed_url>` with `Accept: application/json`, and `Authorization: Bearer <token>` when the connector has a
token. Answer `200` with `Content-Type: application/json` (UTF-8) and the document; anything else is an error the
server names in `unavailable` (a `503` with a JSON error body when the detector has nothing to publish yet, a
`401` for a wrong token). Redirects are not followed. The server reads the feed at most once a minute per
process and gives up after `timeout_s` (20 s by default).

## The document

| Field | Required | What it is |
|:--|:--|:--|
| `schema` | yes | `vulnerability-feed/1` |
| `provider` | yes | the detector's name (`get_provider.provider`) |
| `sees` | no | one sentence on what the detector can and cannot tell (`get_provider.sees`) |
| `scope` | yes | what the detector looks at, one item at least (`get_provider.scope`) |
| `sources` | no | the systems it reads (`get_provider.sources`) |
| `observed_at` | yes | when it last observed, UTC, `YYYY-MM-DDTHH:MM:SSZ` |
| `assets` | yes | inventory@1 `$defs/asset`, each id once |
| `drift` | yes | inventory@1 `$defs/drift` |
| `findings` | yes | exposure@1 `$defs/finding`, the **open** findings only, each id once |
| `checks` | yes | `{id, status}` for **every finding id this observation measured**: `ok` (measured and fine: the finding, if it existed, is gone), `finding` (still observed), `unreachable` (could not be read) |
| `components` | yes | `{asset, partial, components: [exposure@1 $defs/component], notes?}`, one entry per asset at most |
| `exceptions` | yes | exposure@1 `$defs/exception` |
| `unavailable` | yes | `{id, reason}`: the sources the detector could not read this time |

Every list is required, empty when there is nothing: an omitted list is refused, never read as "nothing".
Optional fields are omitted, never `null`. The objects are closed: a field the profiles do not have is refused
(it is usually a misspelt one). The enums are the profiles' (`kind`, `exposure`, `criticality`, `class`,
`severity`). A document that breaks the schema is refused whole: the server answers from none of it and names
the first error (`not a valid vulnerability-feed/1 document: findings/3/severity: ...`).

## What the server makes of it

- **Lists** (`list_assets`, `list_inventory_drift`, `list_findings`, `list_exceptions`) answer the document's
  entries, ordered and filtered as the profiles say, and pass `unavailable` on.
- **A stale feed**, observed longer ago than `max_age_hours` (48 by default), is still listed, with an
  `unavailable` entry `{"id": "feed", "reason": "observed <observed_at>, older than 48 h"}`.
- **An unreadable feed** gives empty lists with `{"id": "feed", "reason": <the cause>}`; a lookup of one asset or
  finding, `get_provider` and `list_components` are refused with the cause.
- **An exception** whose `expires` date has passed is listed `expired: true`, and the finding it covered is no
  longer `excepted`, even if the document, observed before that date, still says so.
- **`verify_finding(id)`**, in this order: a stale feed is `not_measured`; an id among `findings` is `present`
  (measured, `measured_at` = `observed_at`); a check `ok` is `absent` (`measured_ok`, measured); a check
  `finding` is `present`; a check `unreachable` is `unreachable`; an id in no check is `not_measured` ("the
  detector did not measure this finding"). An unreadable feed is `unreachable` (`timeout` when it did not
  answer in time), an invalid one `not_measured`. **Absent is never said without a check `ok`.**

So `checks` is what proves a fix: list there every finding id the observation looked at, the ones it no longer
sees included, with `ok`.

## An example

```json
{
  "schema": "vulnerability-feed/1",
  "provider": "example-monitoring",
  "sees": "Pending security updates and the registry's image scans, once a day; not packages installed by hand.",
  "scope": ["prod"],
  "sources": ["monitoring", "registry"],
  "observed_at": "2026-12-02T05:14:02Z",
  "assets": [
    {"id": "host:db-1", "kind": "host", "name": "db-1", "env": "prod", "exposure": "internal",
     "criticality": "high", "tags": ["spof"], "os": "ubuntu 24.04", "sources": ["monitoring"]},
    {"id": "image:shop/api", "kind": "image", "name": "shop/api", "env": "prod", "exposure": "internal",
     "criticality": "medium", "sources": ["registry"]}
  ],
  "drift": [
    {"id": "host:db-2", "name": "db-2", "kind": "host", "present_in": ["monitoring"],
     "missing_from": ["inventory"], "evidence": ["db-2 reports to monitoring and is in no inventory"]}
  ],
  "findings": [
    {"id": "os:db-1", "class": "os", "title": "Security updates pending on db-1", "severity": "high",
     "asset_ids": ["host:db-1"], "fixable": true, "excepted": false,
     "vulnerabilities": [{"id": "CVE-2024-6387", "package": "openssh-server",
                          "installed_version": "1:9.6p1-3ubuntu13", "fixed_version": "1:9.6p1-3ubuntu13.3"}],
     "evidence": ["1 security update pending"], "remediation_hint": "apt upgrade openssh-server"}
  ],
  "checks": [
    {"id": "os:db-1", "status": "finding"},
    {"id": "image:shop/api", "status": "ok"}
  ],
  "components": [
    {"asset": "host:db-1", "partial": true,
     "components": [{"name": "openssh-server", "version": "1:9.6p1-3ubuntu13", "ecosystem": "deb",
                     "update_available": "1:9.6p1-3ubuntu13.3"}],
     "notes": ["only the packages with a pending update"]}
  ],
  "exceptions": [],
  "unavailable": []
}
```

Here `image:shop/api` was a finding the day before; the registry's scan no longer reports it, so it is not among
`findings` and its check is `ok`: `verify_finding("image:shop/api")` answers `absent: true`, `measured_ok`.
