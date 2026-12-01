---
id: connector.mcp.vuln-advisories
title: Install the vuln-advisories connector
applies_to:
  connector: mcp/vuln-advisories
audience: org_admin
version: 1
reviewed: 2026-11-30
vendor_docs:
  - {title: "OSV API", url: "https://google.github.io/osv.dev/api/"}
  - {title: "NVD CVE API 2.0", url: "https://nvd.nist.gov/developers/vulnerabilities"}
  - {title: "FIRST EPSS API", url: "https://www.first.org/epss/api"}
  - {title: "CISA Known Exploited Vulnerabilities Catalog", url: "https://www.cisa.gov/known-exploited-vulnerabilities-catalog"}
  - {title: "Ubuntu CVE reports", url: "https://ubuntu.com/security/cves"}
  - {title: "endoflife.date API", url: "https://endoflife.date/docs/api"}
egress:
  - api.osv.dev (HTTPS)
  - services.nvd.nist.gov (HTTPS)
  - api.first.org (HTTPS)
  - www.cisa.gov (HTTPS)
  - ubuntu.com (HTTPS)
  - endoflife.date (HTTPS)
fields:
  sources: The public sources to read (osv, nvd, epss, kev, ubuntu, endoflife); empty reads them all.
  nvd_api_key: An NVD API key (optional, secret), for NVD's higher rate limit.
  sla_days_p1: Days to fix a P1 finding (7 by default).
  sla_days_p2: Days to fix a P2 finding (30 by default).
  sla_days_p3: Days to fix a P3 finding (90 by default).
  sla_days_p4: Days to fix a P4 finding (180 by default).
  cache_minutes: How long a source's answer is reused (360 by default).
---

## Before you start

This is the **public advisory data provider** of the `vulnerability` plugin: its server, `vuln-advisories`,
implements the profile `vulnerability/advisories@1` from OSV, NVD, FIRST EPSS, the CISA KEV catalogue, the
Ubuntu CVE tracker and endoflife.date. The agents and the `vuln-management` template come with `vulnerability`,
name the profiles and never the provider. Install both plugins in your organisation.

- The `vulnerability` and `vuln-advisories` plugins installed in your organisation (Catalogue, **Plugins**). The
  server runs in the platform; there is nothing to host. A plugin that brings a server needs a second person's
  approval.
- The server reads **public** advisory databases only, over HTTPS, and sends them nothing but a vulnerability id
  (a CVE, a GHSA, a USN or an OSV id) or a product name (`kubernetes`, `ubuntu`). It never receives an asset name,
  an address or anything else of your organisation, holds no credential of yours and writes nothing.
- Nothing is required: with no field filled, it reads all six sources without an NVD key.

## At NVD (optional)

Without a key, NVD answers 5 requests in 30 seconds per address; the server caches each answer (6 hours by
default), which is enough for a few dozen findings a day. For more, request a free key: open
<https://nvd.nist.gov/developers/request-an-api-key>, give an address of your team (not a person's), confirm the
mail NVD sends and copy the key. Nothing else is needed at the sources.

## Permissions

| What | Where | Why |
|:--|:--|:--|
| HTTPS GET of a vulnerability's record | api.osv.dev, services.nvd.nist.gov, api.first.org, ubuntu.com | its fixed versions, CVSS, EPSS and Ubuntu status |
| HTTPS GET of the catalogue (about 2 MB, cached) | www.cisa.gov | whether it is known exploited |
| HTTPS GET of a product's support cycles | endoflife.date | whether a release is still supported |
| nothing else | | no credential of yours, no write, no other host |

## In Tranibor

Open **Connectors**, add the plugin's `vuln-advisories` connector. Leave `sources` empty (or remove a source your
policy forbids: a source left out is never called). Paste the NVD key in `nvd_api_key` if you have one. Set the
four `sla_days_*` to your policy's deadlines per band if they differ from 7, 30, 90 and 180 days. Save.

## Test it

1. Press **Test** on the connector, then ask an agent of the `vulnerability` plugin for `get_provider`: it names
   the sources you kept and the method `vuln-risk/1`.
2. `get_advisory` on `CVE-2024-3400`: CVSS 10.0, an EPSS score, `kev.listed: true`, and `sources` naming each
   source that answered. A source that could not be reached is under `unavailable`, with the reason.
3. `score_risk` with `vulnerabilities: [CVE-2024-3400]`, `exposure: vpn`, `criticality: low`, `fixable: true`:
   band `P1`, `overrides` naming the CVE (a known exploited vulnerability is P1 whatever else).
4. `get_lifecycle` with `product: kubernetes` and the version your clusters run: its cycle, its end-of-life
   date and the latest supported version.

## When it fails

| You see | What it means | What to do |
|:--|:--|:--|
| `nvd` under `unavailable`, `HTTP 403` or `HTTP 429` | NVD's rate limit | add an NVD key, or raise `cache_minutes` |
| every source under `unavailable` | the platform cannot reach the internet from the server | check the cluster's egress to the six hosts above |
| `refused: ... is not a vulnerability id` | the id is not a CVE, a GHSA, a USN or an OSV id | ask with the id the detector gives |
| `not found: no source knows ...` | a well-formed id no source has published | check the id; a very recent CVE may not be published yet |
| `known: false` from `get_lifecycle` | endoflife.date does not know the product, or that release | use endoflife.date's product name (its URL's last part) |

To revoke, delete the connector. Nothing was created on your side; delete the NVD key at NVD if you made one.
