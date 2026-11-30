# vuln-advisories plugin

The public-advisories server of the [`vulnerability`](../vulnerability) plugin: it serves
`vulnerability/advisories@1` from public advisory databases, and scores a finding's risk deterministically
(method `vuln-risk/1`). Install it with the `vulnerability` plugin; its agents name no provider. **Read-only**:
it reads public data and writes nothing; it never receives anything of the organisation but a vulnerability id
or a product name.

| Part | Path | What it is |
|:--|:--|:--|
| Manifest | [`plugin.yaml`](plugin.yaml) | `vuln-advisories` 0.1.0, requires `vulnerability` |
| Server | [`servers/vuln-advisories.yaml`](servers/vuln-advisories.yaml), [`server/`](server) | `implements: [vulnerability/advisories@1]`, and its `fake` |
| Procedure | [`procedures/connector.mcp.vuln-advisories.md`](procedures/connector.mcp.vuln-advisories.md) | the optional NVD key, the deadlines per band, testing, revoking |

```sh
tranibor plugin validate plugins/vuln-advisories --profiles-from plugins
tranibor plugin pack plugins/vuln-advisories -o vuln-advisories-0.1.0.tar.gz   # same bytes every time
cd plugins/vuln-advisories/server && uv sync --all-extras --dev && uv run pytest -q
```

## Sources

Every field of the connector has a default: with nothing filled it reads all six, without an NVD key.

| Source | Request (GET, HTTPS) | What it gives |
|:--|:--|:--|
| `osv` | `api.osv.dev/v1/vulns/{id}` | aliases, summary, fixed versions per package ecosystem, a CVSS v3 vector (scored here when NVD has none), CWE |
| `nvd` | `services.nvd.nist.gov/rest/json/cves/2.0?cveId=` | CVSS (v3.1, else v4.0, v3.0, v2; NVD's primary score first), CWE, dates, header `apiKey` when configured |
| `epss` | `api.first.org/data/v1/epss?cve=` | EPSS score and percentile, and their date |
| `kev` | `www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json` | known exploitation: date added, due date, known ransomware use (one catalogue, cached) |
| `ubuntu` | `ubuntu.com/security/cves/{CVE}.json` | the status of each package per Ubuntu release, and the fixed version |
| `endoflife` | `endoflife.date/api/{product}.json` | the cycles of a product: end of life, latest version (`get_lifecycle`) |

`egress.hosts` lists exactly these six hosts (port 443); a test holds it equal to the URLs in the code. An id
is accepted only in a strict shape (`CVE-YYYY-NNNN…`, `GHSA-xxxx-xxxx-xxxx`, `USN-N-N`, an OSV id such as
`GO-2024-2631`), anything else is refused before a request is built. For a GHSA, USN or OSV id, the CVE is the
one its OSV record names (a notice naming several CVEs resolves none); for a CVE, the OSV record's other aliases
(a GHSA, a GO-…) are read too, up to three, for the fixed versions per package.

Answers are cached in memory for `cache_minutes` (360 by default), a "not found" as well; an error is never
cached. **A source that fails is named in `unavailable` with its reason, never a silent zero**: a score computed
without it carries a note saying so. A source left out of `sources` is never called; when it is `kev`, the
advisory says so in `unavailable` (its `kev.listed: false` is then not an answer).

## Tools

All four are the profile's, `access: read`, no approval, no undo.

| Tool | What it answers here |
|:--|:--|
| `get_provider` | the instance, `provider: public-advisories`, the sources read, and the method `vuln-risk/1` |
| `get_advisory` | the merged advisory; `sources` names those that knew the id, `unavailable` those that failed; an id no source knows is refused (`not found: ...`) |
| `get_lifecycle` | the release's cycle (longest prefix of the version, or the codename: `noble`), end of life, days remaining, latest in the cycle and latest supported; `known: false` for an unknown product or release |
| `score_risk` | the score under `vuln-risk/1` with each factor, band, days and action (at most 50 vulnerabilities) |

## The risk method `vuln-risk/1`

- base = the highest CVSS base score x 10 among the vulnerabilities; a vulnerability with no CVSS (or that no
  source knows) counts the request's `severity` (critical 95, high 75, medium 50, low 25, unknown 50); nothing to
  go on: 50, with a note.
- likelihood = 0.6 + 0.8 x the highest EPSS percentile (0.6 to 1.4); no EPSS anywhere: 1.0, with a note.
- exposure: public 1.25, internal 1.0, vpn 0.9, unknown 1.1. Criticality: high 1.2, medium 1.0, low 0.8,
  unknown 1.0. Reachable "no": 0.5, otherwise 1.0.
- score = base x likelihood x exposure x criticality x reachable, rounded half up, clamped to 0..100.
- a vulnerability in the KEV catalogue raises the score to 90 at least; `overrides` names it.
- band: 80 and above P1, 60 P2, 35 P3, below P4. `sla_days` is the band's (`sla_days_p1..p4`: 7, 30, 90, 180).
- action: `fix` when a fix is published (`fixable`), `exception` otherwise; the band stays.

Worked examples (tests in `server/tests/test_risk.py`): CVSS 9.8, EPSS percentile 0.97, public, high: 98 x
1.376 x 1.25 x 1.2 = 202.3, so 100, P1, 7 days. CVSS 5.3, percentile 0.10, vpn, low: 53 x 0.68 x 0.9 x 0.8 =
25.95, so 26, P4, 180 days; the same listed in KEV: 90, P1.

## Conformance

`server/tests/test_conformance.py` runs the profile's suite ([`plugins/vulnerability/conformance`](../vulnerability/conformance))
against this server over the fake. The suite is a path dev-dependency of `server/pyproject.toml`
(`tranibor-vulnerability-conformance`, editable), installed by `uv sync --all-extras --dev`; the image installs
no dev group. `server/tests/live/` runs the same suite and a few public facts against the real sources, skipped
without `VULN_ADVISORIES_LIVE=1`.

## The fake

`VULN_ADVISORIES_FAKE=1` answers through an `httpx.MockTransport` with trimmed copies of what the sources
published, so the real request, cache and merge code runs with no network: `CVE-2024-3400` (CVSS 10.0, KEV-listed,
unknown to OSV), `CVE-2024-6387` (CVSS 8.1, high EPSS, fixed in Ubuntu noble), `CVE-2024-28180` (CVSS 4.3, no EPSS
on purpose, fixed versions through its alias `GHSA-c5q2-7r4c-mv6g`), and endoflife.date's `kubernetes` and
`ubuntu`. `CVE-1999-99999` is known by nobody. An instance names itself with `TRANIBOR_INSTANCE_NAME` (default
`vuln-advisories`).

## Not confirmed

The live suite (`VULN_ADVISORIES_LIVE=1`) passed against the six real sources on 2026-11-30, from a network
behind an HTTPS proxy. Not confirmed: NVD's behaviour under its rate limit without a key over a long day (the
cache is the only defence), and that the platform's egress admits each host on 443 as declared.
